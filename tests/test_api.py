"""End-to-end API tests against a real database, with a fake LLM.

Skipped unless TEST_DATABASE is set (run database/setup.py first).
"""
import os

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("TEST_DATABASE"), reason="TEST_DATABASE not set")

from fastapi.testclient import TestClient  # noqa: E402

from backend import llm  # noqa: E402
from backend.main import app  # noqa: E402

TOP_PRODUCTS = """SELECT p.product_name, SUM(s.revenue) AS total_revenue FROM sales s
JOIN products p USING (product_id) WHERE s.order_date >= date_trunc('quarter', CURRENT_DATE)
GROUP BY p.product_name ORDER BY total_revenue DESC LIMIT 5"""


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def fake(monkeypatch, *replies):
    queue = list(replies)
    monkeypatch.setattr(llm, "generate_sql",
                        lambda *a, **k: {"sql": queue.pop(0), "explanation": "x"})
    monkeypatch.setattr(llm, "write_insight", lambda *a: "insight")


def ask(client):
    return client.post("/api/ask", json={"question": "top products?"})


def test_answer_with_share_of_all_products(client, monkeypatch):
    fake(monkeypatch, TOP_PRODUCTS)
    data = ask(client).json()
    assert data["row_count"] == 5
    assert data["chart"] == {"type": "bar", "x": "product_name", "y": "total_revenue"}
    shown = sum(float(r[1]) for r in data["rows"])
    # 8 products exist, so the share must be of all of them, not of the 5 shown.
    assert data["share"]["percent"] < float(data["rows"][0][1]) / shown * 100
    assert client.get("/api/history").json()[0]["question"] == "top products?"


def test_repairs_a_failing_query_once(client, monkeypatch):
    fake(monkeypatch, "SELECT nope FROM sales", "SELECT COUNT(*) AS n FROM sales")
    assert ask(client).json()["rows"] == [[4000]]


def test_never_runs_destructive_sql(client, monkeypatch):
    fake(monkeypatch, "DELETE FROM sales", "DROP TABLE sales")
    assert ask(client).status_code == 422


def test_percent_sign_is_literal(client, monkeypatch):
    fake(monkeypatch, "SELECT COUNT(*) AS n FROM products WHERE product_name LIKE 'Data%'")
    assert ask(client).json()["rows"] == [[1]]


def test_database_role_cannot_write_or_read_history(client):
    import psycopg

    from backend import db

    for sql in ("DELETE FROM sales", "SELECT * FROM app.query_history"):
        with pytest.raises(psycopg.Error):
            with db.reader_pool().connection() as conn:
                conn.execute(sql)


def test_schema_and_frontend(client):
    assert set(client.get("/api/schema").json()["tables"]) == {"sales", "products", "customers", "regions"}
    assert "AI Data" in client.get("/").text


OCTET = {"Content-Type": "application/octet-stream"}


def test_upload_query_and_delete(client, monkeypatch):
    csv_data = b"city,amount\nPune,10\nDelhi,30\nPune,5\n"
    preview = client.post("/api/uploads/preview?filename=shop.csv", content=csv_data, headers=OCTET)
    assert preview.json()["types"] == ["text", "bigint"]
    name = client.post("/api/uploads?filename=shop.csv", content=csv_data, headers=OCTET).json()["name"]
    try:
        assert name in [t["name"] for t in client.get("/api/uploads").json()]
        assert list(client.get(f"/api/schema?dataset={name}").json()["tables"]) == [name]

        fake(monkeypatch, f"SELECT city, SUM(amount) AS total FROM {name} GROUP BY city ORDER BY total DESC")
        data = client.post("/api/ask", json={"question": "by city", "dataset": name}).json()
        assert data["rows"] == [["Delhi", 30], ["Pune", 15]]
        assert data["share"]["percent"] == 66.7

        # A question about an upload cannot reach the sample tables, and vice versa.
        fake(monkeypatch, "SELECT * FROM public.sales", "SELECT * FROM sales")
        assert client.post("/api/ask", json={"question": "sales", "dataset": name}).status_code == 422
        fake(monkeypatch, f"SELECT * FROM uploads.{name}", f"SELECT * FROM uploads.{name}")
        assert ask(client).status_code == 422
    finally:
        assert client.delete(f"/api/uploads/{name}").status_code == 200
    assert client.post("/api/ask", json={"question": "by city", "dataset": name}).status_code == 404


def test_upload_needs_binary_content_type(client):
    reply = client.post("/api/uploads?filename=a.csv", content=b"a\n1\n", headers={"Content-Type": "text/plain"})
    assert reply.status_code == 415
    assert client.delete("/api/uploads/sales").status_code == 404
