"""Two connection pools: a read-only one for generated SQL, one for app history."""
import time
from functools import lru_cache

from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config


@lru_cache
def reader_pool() -> ConnectionPool:
    return ConnectionPool(config.DATABASE_URL, min_size=1, max_size=5, open=True, timeout=10)


@lru_cache
def app_pool() -> ConnectionPool:
    return ConnectionPool(config.APP_DATABASE_URL, min_size=1, max_size=3, open=True, timeout=10)


def close_pools() -> None:
    for factory in (reader_pool, app_pool):
        if factory.cache_info().currsize:
            factory().close()
        factory.cache_clear()


def get_schema(schema: str = config.DATA_SCHEMA, table: str | None = None) -> dict:
    """Tables, columns and foreign keys the reader role can see, optionally one table."""
    with reader_pool().connection() as conn:
        columns = conn.execute(
            """SELECT table_name, column_name, data_type FROM information_schema.columns
               WHERE table_schema = %s AND (%s::text IS NULL OR table_name = %s)
               ORDER BY table_name, ordinal_position""",
            (schema, table, table),
        ).fetchall()
        keys = conn.execute(
            """SELECT c.conrelid::regclass::text, a.attname, c.confrelid::regclass::text, f.attname
               FROM pg_constraint c
               JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
               JOIN pg_attribute f ON f.attrelid = c.confrelid AND f.attnum = c.confkey[1]
               JOIN pg_namespace n ON n.oid = c.connamespace
               WHERE c.contype = 'f' AND n.nspname = %s""",
            (schema,),
        ).fetchall()
        # Sample text values so the model filters with the real spellings.
        samples: dict[tuple, list] = {}
        for name, column, data_type in columns:
            if data_type == "text":
                rows = conn.execute(
                    sql.SQL("SELECT DISTINCT {} FROM {} LIMIT 13").format(
                        sql.Identifier(column), sql.Identifier(schema, name))
                ).fetchall()
                if len(rows) <= 12:
                    samples[(name, column)] = sorted(r[0][:40] for r in rows if r[0] is not None)

    tables: dict[str, list] = {}
    for name, column, data_type in columns:
        tables.setdefault(name, []).append(
            {"name": column, "type": data_type, "values": samples.get((name, column))}
        )
    return {
        "tables": tables,
        "foreign_keys": [f"{t}.{c} -> {ft}.{fc}" for t, c, ft, fc in keys],
    }


def schema_as_text(schema: dict) -> str:
    lines = []
    for table, columns in schema["tables"].items():
        parts = []
        for col in columns:
            values = f" (values: {', '.join(col['values'])})" if col["values"] else ""
            parts.append(f"{col['name']} {col['type']}{values}")
        lines.append(f"{table}: {'; '.join(parts)}")
    lines.append("Foreign keys: " + "; ".join(schema["foreign_keys"]))
    return "\n".join(lines)


def run_query(query: str, schema: str = config.DATA_SCHEMA) -> tuple[list[str], list[list], float]:
    """Run validated SQL in a read-only transaction. Returns columns, rows, seconds."""
    with reader_pool().connection() as conn:
        conn.read_only = True
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(config.STATEMENT_TIMEOUT_MS),),
            )
            cur.execute("SELECT set_config('search_path', %s, true)", (schema,))
            started = time.perf_counter()
            # prepare=False and no parameters, so '%' in the SQL stays literal.
            cur.execute(query, prepare=False)
            rows = cur.fetchmany(config.MAX_ROWS)
            elapsed = time.perf_counter() - started
            columns = [d.name for d in cur.description]
    return columns, [list(r) for r in rows], elapsed


def save_history(question: str, query: str, row_count: int, insight: str, dataset: str) -> None:
    with app_pool().connection() as conn:
        conn.execute(
            """INSERT INTO app.query_history (question, sql, row_count, insight, dataset)
               VALUES (%s,%s,%s,%s,%s)""",
            (question, query, row_count, insight, dataset),
        )


def recent_history(limit: int = 30) -> list[dict]:
    with app_pool().connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT id, question, sql, row_count, insight, dataset, created_at
               FROM app.query_history ORDER BY id DESC LIMIT %s""",
            (limit,),
        )
        return cur.fetchall()
