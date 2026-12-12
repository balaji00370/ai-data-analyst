import pytest

from backend.sql_guard import UnsafeSQL, limit_rows, validate

TABLES = {"sales", "products", "customers", "regions"}


@pytest.mark.parametrize("sql", [
    "SELECT * FROM sales",
    "SELECT product_id, SUM(revenue) FROM public.sales GROUP BY 1",
    "WITH t AS (SELECT * FROM sales) SELECT COUNT(*) FROM t",
    "SELECT product_id FROM sales UNION SELECT product_id FROM products",
    "SELECT EXTRACT(YEAR FROM order_date), date_trunc('month', order_date) FROM sales",
    "SELECT * FROM generate_series(1, 3)",
])
def test_allows_read_only_queries(sql):
    validate(sql, TABLES)


@pytest.mark.parametrize("sql", [
    "DELETE FROM sales",
    "DROP TABLE sales",
    "UPDATE sales SET revenue = 0",
    "SELECT 1; DROP TABLE sales",
    "WITH d AS (DELETE FROM sales RETURNING *) SELECT * FROM d",
    "SELECT * INTO copy FROM sales",
    "SELECT * FROM sales FOR UPDATE",
    "SELECT pg_sleep(10)",
    "SELECT pg_read_file('x')",
    "SELECT set_config('statement_timeout', '0', false)",
    "SELECT query_to_xml('delete from sales', true, true, '')",
    "SELECT * FROM pg_catalog.pg_authid",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM app.query_history",
    "COPY sales TO '/tmp/x'",
    "SET ROLE postgres",
    "not sql at all (",
    "",
])
def test_rejects_unsafe_queries(sql):
    with pytest.raises(UnsafeSQL):
        validate(sql, TABLES)


@pytest.mark.parametrize("sql, expected", [
    ("SELECT * FROM sales", "LIMIT 100"),
    ("SELECT * FROM sales LIMIT 5", "LIMIT 5"),
    ("SELECT * FROM sales LIMIT 99999", "LIMIT 100"),
    ("SELECT * FROM sales LIMIT ALL", "LIMIT 100"),
])
def test_row_limit(sql, expected):
    assert limit_rows(validate(sql, TABLES), 100).endswith(expected)
