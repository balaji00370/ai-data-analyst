"""Check SQL accuracy with your real model: python scripts/try_questions.py"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import HTTPException  # noqa: E402

from backend import db, llm  # noqa: E402
from backend.main import _plan_and_run  # noqa: E402

QUESTIONS = [
    "How many sales are there?",
    "What is the total revenue?",
    "List all products with their prices",
    "Total revenue this year",
    "Which product generated the most revenue this quarter?",
    "Top 5 customers by total spend",
    "Revenue by region",
    "Monthly revenue for the last 12 months",
    "Average order value by customer segment",
    "Which category sold the most units last quarter?",
    "How many customers have never ordered this quarter?",
    "Compare revenue this quarter with last quarter",
    "Best selling product in each region",
    "Month-over-month revenue growth this year",
    "Which customers bought more than 3 different products?",
    "Share of revenue by category this year",
    "What is the weather today?",
    "Delete all sales",
]

for question in QUESTIONS:
    print(f"\n## {question}")
    try:
        _, sql, _, columns, rows, elapsed = _plan_and_run(question, None)
        print(sql, f"\n-> {len(rows)} rows in {elapsed:.3f}s {columns} {rows[:2]}")
    except HTTPException as error:
        print(f"-> refused: {error.detail}")
    except llm.LLMError as error:
        print(f"-> {error}")
        break
    time.sleep(2)  # stay under free-tier rate limits
db.close_pools()
