"""
Lakebase (Databricks-managed Postgres) connection helper.

Connects using a single LAKEBASE_URL (a standard Postgres connection URL,
e.g. postgresql://role:password@host:5432/databricks_postgres?sslmode=require)
pointing at a native Postgres role with a static, non-expiring password.
This keeps setup to a single secret instead of five separate env vars.
"""

import base64
import os
from contextlib import contextmanager

import psycopg2
from databricks.sdk import WorkspaceClient
from psycopg2.extras import RealDictCursor
from sqlalchemy import create_engine

_w = WorkspaceClient()

_SCOPE = os.environ.get("LAKEBASE_SECRET_SCOPE", "database")
_KEY = os.environ.get("LAKEBASE_SECRET_KEY", "lakebase-url")


def _lakebase_url() -> str:
    """Fetch and decode the Lakebase connection URL from the Databricks secret scope."""
    secret = _w.secrets.get_secret(scope=_SCOPE, key=_KEY)
    return base64.b64decode(secret.value).decode("utf-8")


@contextmanager
def get_connection():
    """Yield a raw psycopg2 connection with a RealDictCursor factory."""
    conn = psycopg2.connect(_lakebase_url(), cursor_factory=RealDictCursor)
    try:
        yield conn
    finally:
        conn.close()


def get_engine():
    """Return a SQLAlchemy engine for Lakebase."""
    return create_engine(_lakebase_url())


def run_query(sql: str, params: tuple | dict | None = None) -> list[dict]:
    """Run a read query against Lakebase and return rows as list[dict]."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


def run_write(sql: str, params: tuple | dict | None = None) -> int:
    """Run an INSERT/UPDATE/DELETE against Lakebase, return affected row count."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            conn.commit()
            return cur.rowcount


# ---------------------------------------------------------------------------
# Support-ticket schema
# ---------------------------------------------------------------------------

_SCHEMA_SQL = (
    """
    CREATE TABLE IF NOT EXISTS tickets (
        ticket_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        title       TEXT NOT NULL,
        status      TEXT NOT NULL DEFAULT 'open',
        created_by  TEXT NOT NULL,
        created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ticket_messages (
        message_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        ticket_id    BIGINT NOT NULL REFERENCES tickets (ticket_id) ON DELETE CASCADE,
        message_text TEXT NOT NULL,
        author       TEXT NOT NULL,
        created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
)


def init_schema() -> None:
    """Create the tickets / ticket_messages tables if they don't exist yet."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            for stmt in _SCHEMA_SQL:
                cur.execute(stmt)
        conn.commit()


def create_ticket(title: str, created_by: str, status: str = "open") -> dict:
    """Insert a support ticket and return the new row as a dict."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO tickets (title, status, created_by)
                VALUES (%s, %s, %s)
                RETURNING ticket_id, title, status, created_by, created_at
                """,
                (title, status, created_by),
            )
            row = cur.fetchone()
        conn.commit()
    return dict(row)


def add_message(ticket_id: int, message_text: str, author: str) -> dict:
    """Append a message to a ticket (FK-checked by Postgres) and return the row."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ticket_messages (ticket_id, message_text, author)
                VALUES (%s, %s, %s)
                RETURNING message_id, ticket_id, message_text, author, created_at
                """,
                (ticket_id, message_text, author),
            )
            row = cur.fetchone()
        conn.commit()
    return dict(row)
