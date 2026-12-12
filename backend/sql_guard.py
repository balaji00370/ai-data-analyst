"""Validate LLM-written SQL before it runs.

This is the second line of defence. The first is the database itself: the query
runs as a role that only has SELECT on the data tables.
"""
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError


class UnsafeSQL(ValueError):
    pass


_FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Drop, exp.Create,
    exp.Alter, exp.TruncateTable, exp.Grant, exp.Command, exp.Set,
    exp.Into, exp.Lock, exp.Copy,
)
# Functions that read server files, sleep, change settings or run SQL from a string.
_FORBIDDEN_PREFIXES = (
    "pg_", "lo_", "dblink", "query_to_", "table_to_", "schema_to_",
    "database_to_", "cursor_to_", "set_config", "current_setting",
)


def _function_name(node: exp.Func) -> str:
    name = node.name if isinstance(node, exp.Anonymous) else node.sql_name()
    return name.lower()


def validate(sql: str, allowed_tables: set[str], schema: str = "public") -> exp.Query:
    """Return the parsed query if it is a single read-only SELECT, else raise."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except SqlglotError as error:
        raise UnsafeSQL(f"Could not parse SQL: {error}") from error
    if len(statements) != 1:
        raise UnsafeSQL("Exactly one statement is allowed.")

    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        raise UnsafeSQL("Only SELECT queries are allowed.")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise UnsafeSQL(f"{type(node).__name__} is not allowed.")
        if isinstance(node, exp.Func) and _function_name(node).startswith(_FORBIDDEN_PREFIXES):
            raise UnsafeSQL(f"Function {_function_name(node)} is not allowed.")
        if isinstance(node, exp.Table):
            if isinstance(node.this, exp.Func):  # set-returning function in FROM
                continue
            name, db = node.name.lower(), node.db.lower()
            if not db and name in cte_names:
                continue
            if db not in ("", schema) or name not in allowed_tables:
                raise UnsafeSQL(f"Table {node.sql(dialect='postgres')} is not available.")
    return tree


def limit_rows(tree: exp.Query, max_rows: int) -> str:
    """Render the query with an outer LIMIT no larger than max_rows."""
    limit = tree.args.get("limit")
    value = limit.args.get("expression") if isinstance(limit, exp.Limit) else None
    keep = isinstance(value, exp.Literal) and value.is_int and int(value.this) <= max_rows
    if not keep:
        tree = tree.limit(max_rows)
    return tree.sql(dialect="postgres", pretty=True)
