import base64
import logging
import secrets
from contextlib import asynccontextmanager
from functools import lru_cache

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, Field

from . import analysis, config, db, llm, sql_guard, uploads

log = logging.getLogger("analyst")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_app):
    yield
    db.close_pools()


app = FastAPI(title="AI Data Analyst", lifespan=lifespan)


def _password_ok(header: str) -> bool:
    """Check an HTTP Basic header. Any user name is accepted."""
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        password = base64.b64decode(encoded, validate=True).split(b":", 1)[1]
    except (ValueError, IndexError):
        return False
    return secrets.compare_digest(password, config.APP_PASSWORD.encode())


@app.middleware("http")
async def require_password(request: Request, call_next):
    # /healthz stays open so the host can check that the app is up.
    if (config.APP_PASSWORD and request.url.path != "/healthz"
            and not _password_ok(request.headers.get("authorization", ""))):
        return PlainTextResponse("Password required.", 401,
                                 {"WWW-Authenticate": 'Basic realm="AI Data Analyst"'})
    return await call_next(request)


@app.get("/healthz")
def healthz():
    return {"ok": True}


class Previous(BaseModel):
    question: str = Field(max_length=500)
    sql: str = Field(max_length=5000)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    previous: Previous | None = None
    dataset: str = Field(default="sample", max_length=63)


@lru_cache
def cached_schema() -> dict:
    return db.get_schema()


def _db_down(error: Exception) -> HTTPException:
    log.error("database unavailable: %s", error)
    return HTTPException(503, "Cannot reach the database. Run database/setup.py and check .env.")


def _dataset_schema(dataset: str) -> tuple[str, dict]:
    """Database schema name and table details for the chosen dataset."""
    if dataset == "sample":
        return config.DATA_SCHEMA, cached_schema()
    if dataset not in [t["name"] for t in uploads.list_tables()]:
        raise HTTPException(404, "That uploaded file no longer exists. Pick another data source.")
    return uploads.SCHEMA, db.get_schema(uploads.SCHEMA, dataset)


def _plan_and_run(question: str, previous: dict | None, dataset: str = "sample"):
    """Generate SQL, validate, execute; give the model one chance to repair it."""
    namespace, schema = _dataset_schema(dataset)
    schema_text, tables = db.schema_as_text(schema), set(schema["tables"])
    failure = None
    for attempt in range(2):
        reply = llm.generate_sql(question, schema_text, previous, failure, dataset == "sample")
        if not reply["sql"]:
            raise HTTPException(422, reply["explanation"] or "That cannot be answered from this data.")
        try:
            tree = sql_guard.validate(reply["sql"], tables, namespace)
            final_sql = sql_guard.limit_rows(tree, config.MAX_ROWS)
            columns, rows, elapsed = db.run_query(final_sql, namespace)
            return tree, final_sql, reply["explanation"], columns, rows, elapsed
        except psycopg.errors.QueryCanceled as error:
            raise HTTPException(422, "The query took too long. Try a narrower question.") from error
        except (psycopg.OperationalError, PoolTimeout):
            raise
        except (sql_guard.UnsafeSQL, psycopg.Error) as error:
            log.warning("attempt %d failed: %s | sql=%s", attempt + 1, error, reply["sql"])
            failure = (reply["sql"], str(error))
    raise HTTPException(422, "I couldn't answer that. Try rephrasing the question.")


@app.post("/api/ask")
def ask(request: AskRequest):
    question = request.question.strip()
    previous = request.previous.model_dump() if request.previous else None
    try:
        tree, sql, explanation, columns, rows, elapsed = _plan_and_run(question, previous, request.dataset)
    except llm.LLMError as error:
        log.error("%s", error)
        raise HTTPException(503, str(error)) from error
    except (psycopg.OperationalError, PoolTimeout) as error:
        raise _db_down(error) from error

    share = None
    totals = analysis.total_query(tree, columns)
    if totals and rows:
        try:
            _, total_rows, _ = db.run_query(
                totals[0], config.DATA_SCHEMA if request.dataset == "sample" else uploads.SCHEMA)
            share = analysis.top_share(columns, rows, totals[1], total_rows[0][0])
        except (psycopg.Error, PoolTimeout) as error:
            log.warning("share not computed: %s", error)

    facts = []
    if share:
        facts.append(f"{share['label']} is {share['percent']}% of the total {share['column']} "
                     "across all groups matching the query.")
    if rows:
        try:
            insight = llm.write_insight(question, columns, rows, facts, request.dataset == "sample")
        except llm.LLMError as error:
            log.warning("insight not generated: %s", error)
            insight = analysis.fallback_insight(columns, rows)
    else:
        insight = analysis.fallback_insight(columns, rows)

    try:
        db.save_history(question, sql, len(rows), insight, request.dataset)
    except (psycopg.Error, PoolTimeout) as error:
        log.warning("history not saved: %s", error)

    return {
        "question": question, "dataset": request.dataset, "sql": sql, "explanation": explanation,
        "columns": columns, "rows": rows, "row_count": len(rows),
        "exec_time": round(elapsed, 3), "insight": insight,
        "chart": analysis.chart_hint(columns, rows), "share": share,
    }


async def _file_body(request: Request) -> bytes:
    # This content type forces a CORS preflight, so other websites cannot post files here.
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Send the file as application/octet-stream.")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > uploads.MAX_BYTES:
            raise HTTPException(413, "The file is larger than 5 MB.")
    return bytes(data)


def _upload_action(action, *args):
    try:
        return action(*args)
    except uploads.UploadError as error:
        raise HTTPException(422, str(error)) from error
    except psycopg.errors.InsufficientPrivilege as error:
        raise HTTPException(503, "Uploads are not set up. Run database/setup.py again.") from error
    except psycopg.errors.InvalidSchemaName as error:
        raise HTTPException(503, "Uploads are not set up. Run database/setup.py again.") from error
    except psycopg.DataError as error:
        raise HTTPException(422, f"Some data could not be stored: {error}") from error
    except (psycopg.OperationalError, PoolTimeout) as error:
        raise _db_down(error) from error


@app.post("/api/uploads/preview")
async def preview_upload(filename: str, request: Request):
    data = await _file_body(request)
    columns, types, rows = await run_in_threadpool(_upload_action, uploads.parse, filename, data)
    return {"columns": columns, "types": types, "rows": rows[:5], "row_count": len(rows)}


@app.post("/api/uploads")
async def save_upload(filename: str, request: Request):
    data = await _file_body(request)
    return await run_in_threadpool(_upload_action, uploads.create_table, filename, data)


@app.get("/api/uploads")
def list_uploads():
    return _upload_action(uploads.list_tables)


@app.delete("/api/uploads/{name}")
def delete_upload(name: str):
    if not _upload_action(uploads.delete_table, name):
        raise HTTPException(404, "No such upload.")
    return {"deleted": name}


@app.get("/api/schema")
def schema(dataset: str = "sample"):
    try:
        return _dataset_schema(dataset)[1]
    except (psycopg.Error, PoolTimeout) as error:
        raise _db_down(error) from error


@app.get("/api/history")
def history():
    try:
        return db.recent_history()
    except (psycopg.Error, PoolTimeout) as error:
        raise _db_down(error) from error


@app.get("/api/settings")
def settings():
    return {"model": config.LLM_MODEL, "llm_configured": bool(config.LLM_API_KEY),
            "max_rows": config.MAX_ROWS, "timeout_ms": config.STATEMENT_TIMEOUT_MS}


app.mount("/", StaticFiles(directory=config.ROOT / "frontend", html=True), name="frontend")
