"""Create the database, load sample data, create limited roles and write .env.

    python database/setup.py            # first run
    python database/setup.py --reset    # drop and reload the sample tables

Hosted databases: set ADMIN_DATABASE_URL to the provider's connection string. The
database must already exist, and its user needs permission to create roles.
"""
import argparse
import getpass
import os
import secrets
from pathlib import Path
from urllib.parse import quote

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ROLES = ("analytics_reader", "analytics_app")


def write_env(env_path: Path, values: dict) -> None:
    """Update the given keys in .env and keep everything else."""
    source = env_path if env_path.exists() else ROOT / ".env.example"
    lines, seen = source.read_text(encoding="utf-8").splitlines(), set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in values:
            lines[i] = f"{key}={values[key]}"
            seen.add(key)
    lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--admin-user", default="postgres")
    parser.add_argument("--database", default="analytics_db")
    parser.add_argument("--env-file", default=str(ROOT / ".env"))
    parser.add_argument("--reset", action="store_true", help="drop and reload the sample tables")
    args = parser.parse_args()

    admin_url = os.getenv("ADMIN_DATABASE_URL")
    if admin_url:
        info = conninfo_to_dict(admin_url)
        args.host, args.port = info["host"], int(info.get("port", 5432))
        args.database = info["dbname"]
        admin = dict(host=args.host, port=args.port, user=info["user"], password=info["password"])
        first_database = args.database
    else:
        password = os.getenv("PGPASSWORD")
        if password is None:
            password = getpass.getpass(f"Password for PostgreSQL user '{args.admin_user}': ")
        admin = dict(host=args.host, port=args.port, user=args.admin_user, password=password)
        first_database = "postgres"

    with psycopg.connect(**admin, dbname=first_database, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (args.database,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(args.database)))
        passwords = {}
        for role in ROLES:
            passwords[role] = secrets.token_urlsafe(18)
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
            conn.execute(sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(
                sql.SQL("ALTER" if exists else "CREATE"), sql.Identifier(role),
                sql.Literal(passwords[role])))

    with psycopg.connect(**admin, dbname=args.database) as conn:  # one transaction
        loaded = conn.execute("SELECT to_regclass('public.sales')").fetchone()[0]
        if loaded and args.reset:
            conn.execute("DROP TABLE sales, customers, products, regions")
        if not loaded or args.reset:
            conn.execute((HERE / "schema.sql").read_text(encoding="utf-8"))
            conn.execute((HERE / "seed.sql").read_text(encoding="utf-8"))
        else:
            print("Sample tables already exist; keeping them (use --reset to reload).")
        conn.execute("""
            REVOKE CREATE ON SCHEMA public FROM PUBLIC;
            GRANT USAGE ON SCHEMA public TO analytics_reader;
            GRANT SELECT ON regions, products, customers, sales TO analytics_reader;
            ALTER ROLE analytics_reader SET default_transaction_read_only = on;
            ALTER ROLE analytics_reader SET statement_timeout = '5s';
            GRANT USAGE ON SCHEMA app TO analytics_app;
            GRANT SELECT, INSERT ON app.query_history TO analytics_app;
            ALTER TABLE app.query_history ADD COLUMN IF NOT EXISTS dataset text NOT NULL DEFAULT 'sample';
            -- Uploaded files: the app role creates tables here, the reader can only read them.
            CREATE SCHEMA IF NOT EXISTS uploads;
            GRANT USAGE, CREATE ON SCHEMA uploads TO analytics_app;
            GRANT USAGE ON SCHEMA uploads TO analytics_reader;
        """)

    def url(role):
        return f"postgresql://{role}:{quote(passwords[role])}@{args.host}:{args.port}/{args.database}"

    write_env(Path(args.env_file), {
        "DATABASE_URL": url("analytics_reader"),
        "APP_DATABASE_URL": url("analytics_app"),
    })
    print(f"Done. Connection settings written to {args.env_file}")


if __name__ == "__main__":
    main()
