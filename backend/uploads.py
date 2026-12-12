"""Turn a CSV or Excel file into a table in the `uploads` schema."""
import csv
import io
import re
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from psycopg import sql

from . import db

SCHEMA = "uploads"
MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 50_000
MAX_COLUMNS = 60
MAX_TABLES = 20
_RESERVED = {
    "all", "and", "any", "as", "asc", "case", "check", "column", "default", "desc",
    "distinct", "else", "end", "from", "group", "limit", "offset", "order", "select",
    "table", "then", "to", "user", "when", "where", "window", "with",
}
# Day-first formats come before month-first ones.
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%b-%Y", "%d %b %Y")
_TIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M")
_NUMBER = re.compile(r"^-?[₹$]?(\d+|\d{1,3}(,\d{2,3})+)(\.\d+)?$")


class UploadError(ValueError):
    pass


def identifier(text: str, fallback: str) -> str:
    name = re.sub(r"\W+", "_", str(text or "").strip().lower()).strip("_")[:50] or fallback
    if name[0].isdigit() or name.startswith("pg_"):
        name = "c_" + name
    return name + "_col" if name in _RESERVED else name


def _unique(names: list[str]) -> list[str]:
    seen: list[str] = []
    for name in names:
        candidate, n = name, 2
        while candidate in seen:
            candidate, n = f"{name}_{n}", n + 1
        seen.append(candidate)
    return seen


def _csv_rows(data: bytes):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    if "\x00" in text:
        raise UploadError("This does not look like a text CSV file.")
    try:
        dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    try:
        yield from csv.reader(io.StringIO(text), delimiter=delimiter)
    except csv.Error as error:
        raise UploadError(f"Could not read the CSV file: {error}") from error


def _excel_rows(data: bytes):
    from openpyxl import load_workbook

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(i.file_size for i in archive.infolist()) > 20 * MAX_BYTES:
                raise UploadError("The Excel file is too large when unpacked.")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        yield from book.worksheets[0].iter_rows(values_only=True)
    except UploadError:
        raise
    except Exception as error:  # openpyxl raises many types for damaged files
        raise UploadError("Could not read the Excel file. Save it as .xlsx and try again.") from error


def _read(filename: str, data: bytes) -> tuple[list[str], list[list]]:
    if len(data) > MAX_BYTES:
        raise UploadError("The file is larger than 5 MB.")
    lower = filename.lower()
    if lower.endswith((".csv", ".tsv", ".txt")):
        source = _csv_rows(data)
    elif lower.endswith(".xlsx"):
        source = _excel_rows(data)
    else:
        raise UploadError("Upload a .csv or .xlsx file.")

    header, rows = None, []
    for raw in source:
        row = [v.strip() or None if isinstance(v, str) else v for v in raw]
        if all(v is None for v in row):
            continue
        if header is None:
            while row and row[-1] is None:
                row.pop()
            if len(row) > MAX_COLUMNS:
                raise UploadError(f"Files can have at most {MAX_COLUMNS} columns.")
            header = _unique([identifier(v, f"column_{i + 1}") for i, v in enumerate(row)])
            continue
        if len(rows) >= MAX_ROWS:
            raise UploadError(f"Files can have at most {MAX_ROWS:,} rows.")
        rows.append((row + [None] * len(header))[: len(header)])
    if not header or not rows:
        raise UploadError("The file needs a header row and at least one row of data.")
    return header, rows


def _number(value) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value))
        return number if number.is_finite() else None
    text = str(value).replace(" ", "")
    if not _NUMBER.match(text) or re.match(r"^-?0\d", text):  # keep codes like 00123 as text
        return None
    try:
        return Decimal(re.sub(r"[₹$,]", "", text))
    except InvalidOperation:
        return None


def _dates(values: list, formats: tuple, as_date: bool) -> list | None:
    for fmt in formats:
        converted = []
        for value in values:
            if isinstance(value, datetime) and (not as_date or value.time() == datetime.min.time()):
                converted.append(value.date() if as_date else value)
            elif isinstance(value, date) and not isinstance(value, datetime) and as_date:
                converted.append(value)
            elif isinstance(value, str):
                try:
                    parsed = datetime.strptime(value, fmt)
                except ValueError:
                    break
                converted.append(parsed.date() if as_date else parsed)
            else:
                break
        else:
            return converted
    return None


def _convert(values: list) -> tuple[str, list]:
    """Pick one PostgreSQL type for a column and convert its values."""
    present = [v for v in values if v is not None]
    converted, kind = None, "text"
    if present:
        numbers = [_number(v) for v in present]
        if all(n is not None for n in numbers):
            whole = all(n == n.to_integral_value() and abs(n) < 10**18 for n in numbers)
            kind, converted = ("bigint", [int(n) for n in numbers]) if whole else ("numeric", numbers)
        elif (found := _dates(present, _DATE_FORMATS, True)) is not None:
            kind, converted = "date", found
        elif (found := _dates(present, _TIME_FORMATS, False)) is not None:
            kind, converted = "timestamp", found
    if converted is None:
        converted = [str(v)[:2000] for v in present]
    queue = iter(converted)
    return kind, [None if v is None else next(queue) for v in values]


def parse(filename: str, data: bytes) -> tuple[list[str], list[str], list[list]]:
    """Return column names, column types and converted rows."""
    header, rows = _read(filename, data)
    converted = [_convert([r[i] for r in rows]) for i in range(len(header))]
    types = [kind for kind, _ in converted]
    return header, types, [list(r) for r in zip(*(values for _, values in converted))]


def list_tables() -> list[dict]:
    with db.app_pool().connection() as conn:
        found = conn.execute(
            """SELECT c.relname, obj_description(c.oid, 'pg_class') FROM pg_class c
               JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = %s AND c.relkind = 'r' ORDER BY c.oid DESC""",
            (SCHEMA,),
        ).fetchall()
    return [{"name": name, "file": comment or name} for name, comment in found]


def create_table(filename: str, data: bytes) -> dict:
    header, types, rows = parse(filename, data)
    existing = [t["name"] for t in list_tables()]
    if len(existing) >= MAX_TABLES:
        raise UploadError(f"You already have {MAX_TABLES} uploads. Delete one first.")
    stem = re.sub(r"\.[^.]+$", "", filename)
    name = _unique(existing + ["sample", identifier(stem, "upload")])[-1]
    table = sql.Identifier(SCHEMA, name)
    columns = sql.SQL(", ").join(
        sql.SQL("{} {}").format(sql.Identifier(c), sql.SQL(t)) for c, t in zip(header, types)
    )
    with db.app_pool().connection() as conn, conn.cursor() as cur:  # one transaction
        cur.execute(sql.SQL("CREATE TABLE {} ({})").format(table, columns))
        with cur.copy(sql.SQL("COPY {} FROM STDIN").format(table)) as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(sql.SQL("COMMENT ON TABLE {} IS {}").format(table, sql.Literal(filename[:200])))
        cur.execute(sql.SQL("GRANT SELECT ON {} TO analytics_reader").format(table))
    return {"name": name, "file": filename, "row_count": len(rows)}


def delete_table(name: str) -> bool:
    if name not in [t["name"] for t in list_tables()]:
        return False
    with db.app_pool().connection() as conn:
        conn.execute(sql.SQL("DROP TABLE {}").format(sql.Identifier(SCHEMA, name)))
    return True
