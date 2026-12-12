# AI Data Analyst

Ask your database questions in plain English. The app writes SQL, runs it safely,
and shows a table, a chart and a short insight.

Python · FastAPI · PostgreSQL · any OpenAI-compatible LLM · vanilla JS + Chart.js

```
Question ─▶ LLM writes SQL ─▶ SQL guard ─▶ PostgreSQL (read-only role)
                 ▲                                   │
                 └──── one retry on error ◀──────────┤
                                                     ▼
          UI ◀── insight (LLM) ◀── totals, share, chart type (Python)
```

## Run it (Windows PowerShell)

Needs Python 3.11+ and a running PostgreSQL.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python database\setup.py        # asks for your postgres password
notepad .env                                    # paste your LLM_API_KEY
.\.venv\Scripts\python -m uvicorn backend.main:app
```

Open http://127.0.0.1:8000.

If you move or rename the project folder, delete `.venv` and create it again.

## Sample questions

- Which product generated the most revenue this quarter?
- Monthly revenue for the last 12 months
- Revenue by region this year
- Which category sold the most units last quarter?

## Upload your own file

Use **Upload CSV / Excel** (first sheet only, up to 5 MB, 50,000 rows, 60 columns). Check the
preview, save, then ask questions. Each file becomes a table in the `uploads` schema, and you
can delete it from the same screen. Dates like 03/04/2026 are read day-first.

If you set up the database before this feature existed, run `database\setup.py` once more
and restart the app.

## Safety

1. Generated SQL runs as `analytics_reader`, which can only `SELECT` the four data tables,
   inside a read-only transaction with a timeout.
2. The SQL is parsed first: one `SELECT` only, known tables only, no file, sleep or
   settings functions.
3. Results are capped at `MAX_ROWS`.
4. Model output is shown as text, never as HTML.

Result rows (up to 50) and sample category values are sent to your LLM provider.
Do not point it at sensitive data without checking the provider's terms.

Set `APP_PASSWORD` before putting it on the public internet. There is **no rate limit** and only that one shared password.

## Tests

```powershell
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest                       # guard tests
$env:TEST_DATABASE=1; .\.venv\Scripts\python -m pytest  # plus API tests (needs the database)
.\.venv\Scripts\python scripts\try_questions.py         # SQL accuracy with your real model
```

The API tests add a few rows to the query history.

## Render

1. On https://dashboard.render.com choose **New → Blueprint** and pick this repository.
2. Enter `LLM_API_KEY` and `APP_PASSWORD` when asked, then apply.
3. Open the service URL. The browser asks for a password: any user name, your `APP_PASSWORD`.

On the free plan the app sleeps after 15 idle minutes (about a minute to wake), and the
database expires 30 days after it is created.

## Docker

```
POSTGRES_PASSWORD=choose-one LLM_API_KEY=your-key docker compose up --build
```
