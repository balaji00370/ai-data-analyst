"""Numbers and chart choice are computed here, not by the LLM."""
from datetime import date
from decimal import Decimal

from sqlglot import exp

TIME_WORDS = ("date", "day", "week", "month", "quarter", "year")


def _is_number(value) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _numeric_columns(columns: list, rows: list) -> list[int]:
    found = []
    for i, name in enumerate(columns):
        values = [r[i] for r in rows if r[i] is not None]
        lowered = name.lower()
        is_key = lowered in ("id", "rank", "year", "month", "quarter") or lowered.endswith("_id")
        if values and all(map(_is_number, values)) and not is_key:
            found.append(i)
    return found


def chart_hint(columns: list, rows: list) -> dict | None:
    numeric = _numeric_columns(columns, rows)
    if not 2 <= len(rows) <= 50 or not numeric or len(columns) < 2:
        return None
    x = next((i for i in range(len(columns)) if i not in numeric), None)
    if x is None:
        return None
    is_time = isinstance(rows[0][x], date) or any(w in columns[x].lower() for w in TIME_WORDS)
    return {"type": "line" if is_time else "bar", "x": columns[x], "y": columns[numeric[0]]}


def total_query(tree: exp.Query, columns: list) -> tuple[str, str] | None:
    """SQL for the grand total of the first SUM/COUNT column, ignoring the outer LIMIT.

    Returns None when adding up groups would not give a meaningful total.
    """
    if not isinstance(tree, exp.Select) or not tree.args.get("group"):
        return None
    if any(tree.args.get(k) for k in ("having", "distinct", "offset")):
        return None
    for projection in tree.expressions:
        inner = projection.unalias()
        additive = isinstance(inner, exp.Sum) or isinstance(inner, exp.Count)
        if additive and not inner.find(exp.Distinct) and projection.alias_or_name in columns:
            full = tree.copy()
            full.set("limit", None)
            full.set("order", None)
            column = projection.alias_or_name
            quoted = column.replace('"', '""')
            return (f'SELECT SUM(t."{quoted}") FROM ({full.sql(dialect="postgres")}) AS t', column)
    return None


def top_share(columns: list, rows: list, column: str, total) -> dict | None:
    """Share of the grand total held by the largest row."""
    if not total or total <= 0 or not rows or column not in columns:
        return None
    y = columns.index(column)
    values = [r for r in rows if r[y] is not None]
    if not values or any(r[y] < 0 for r in values):
        return None
    top = max(values, key=lambda r: r[y])
    label = next((str(v) for i, v in enumerate(top) if i != y and not _is_number(v)), "Top result")
    return {"label": label, "percent": round(float(top[y]) / float(total) * 100, 1), "column": column}


def fallback_insight(columns: list, rows: list) -> str:
    if not rows:
        return "No data matched this question."
    first = ", ".join(f"{c.replace('_', ' ')}: {v}" for c, v in zip(columns, rows[0]))
    return f"{len(rows)} row(s) returned. First row: {first}."
