import io
from datetime import date
from decimal import Decimal

import pytest
from openpyxl import Workbook

from backend.uploads import UploadError, identifier, parse


def test_types_and_headers():
    data = ('Order Date,Order,Amount (INR),Code,Note,Note\n'
            '13/04/2026,1,"1,23,456.50",007,hello,a\n'
            '02/05/2026,2,₹99,012,,b\n').encode()
    columns, types, rows = parse("x.csv", data)
    assert columns == ["order_date", "order_col", "amount_inr", "code", "note", "note_2"]
    assert types == ["date", "bigint", "numeric", "text", "text", "text"]
    assert rows[1][0] == date(2026, 5, 2)  # day first
    assert rows[0][2] == Decimal("123456.50")
    assert rows[0][3] == "007" and rows[1][4] is None


def test_semicolons_and_old_encoding():
    columns, _, rows = parse("x.csv", "name;city\nJosé;Pune\n".encode("cp1252"))
    assert columns == ["name", "city"] and rows == [["José", "Pune"]]


def test_excel():
    book = Workbook()
    book.active.append(["Item", "Qty", "Sold"])
    book.active.append(["Pen", 3, date(2026, 1, 5)])
    buffer = io.BytesIO()
    book.save(buffer)
    columns, types, rows = parse("x.xlsx", buffer.getvalue())
    assert types == ["text", "bigint", "date"] and rows == [["Pen", 3, date(2026, 1, 5)]]


@pytest.mark.parametrize("name, data", [
    ("x.pdf", b"%PDF"), ("x.csv", b""), ("x.csv", b"only,header\n"),
    ("x.xlsx", b"not a zip"), ("x.csv", b"a\x00b\n1\n"),
    ("x.csv", b"a\n" + b"1\n" * 50_001),
])
def test_rejects_bad_files(name, data):
    with pytest.raises(UploadError):
        parse(name, data)


def test_identifiers_are_safe():
    assert identifier('a"; DROP TABLE x; --', "c") == "a_drop_table_x"
    assert identifier("pg_thing", "c") == "c_pg_thing"
    assert identifier("2026 sales", "c") == "c_2026_sales"
