"""
Support Ticket App (Databricks App).

A small internal support system:
- View all support tickets
- Select a ticket and view its messages
- Create a new ticket
- Add a message to an existing ticket
- Update a ticket's status

All ticket data is read from and written to Lakebase
(Databricks-managed Postgres) via lakebase.py - nothing is hard-coded.

Run locally:
    python app.py
Deploy as a Databricks App using app.yaml.
"""

import logging
import os

from databricks.sdk import WorkspaceClient
from flask import Flask, abort, redirect, render_template, request, url_for

import lakebase

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ticket-app")

app = Flask(__name__)
_w = WorkspaceClient()

TICKET_STATUSES = ("open", "in_progress", "resolved", "closed")


def ensure_tables():
    """Create the tickets / ticket_messages tables in Lakebase if needed."""
    lakebase.run_write(
        """
        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            title       TEXT NOT NULL,
            status      TEXT NOT NULL DEFAULT 'open',
            created_by  TEXT NOT NULL,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    lakebase.run_write(
        """
        CREATE TABLE IF NOT EXISTS ticket_messages (
            message_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            ticket_id    BIGINT NOT NULL REFERENCES tickets (ticket_id) ON DELETE CASCADE,
            message_text TEXT NOT NULL,
            author       TEXT NOT NULL,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )


def _current_user_email() -> str:
    """
    Resolve the current user's email.

    Databricks Apps injects the logged-in user's identity via the
    X-Forwarded-Email header on every request. Fall back to the Databricks
    SDK's current_user API for local development where that header isn't set.
    """
    header_email = request.headers.get("X-Forwarded-Email")
    if header_email:
        return header_email
    return _w.current_user.me().user_name


def _all_tickets() -> list[dict]:
    """All tickets with their message counts, newest first."""
    return lakebase.run_query(
        """
        SELECT t.ticket_id, t.title, t.status, t.created_by, t.created_at,
               count(m.message_id) AS message_count
        FROM tickets t
        LEFT JOIN ticket_messages m ON m.ticket_id = t.ticket_id
        GROUP BY t.ticket_id, t.title, t.status, t.created_by, t.created_at
        ORDER BY t.created_at DESC
        """
    )


@app.route("/healthz")
def healthz():
    return {"status": "ok"}


@app.errorhandler(Exception)
def handle_exception(err):
    logger.exception("Unhandled exception while processing request")
    status_code = getattr(err, "code", 500)
    if not isinstance(status_code, int):
        status_code = 500
    return f"Error: {err}", status_code


@app.route("/")
def list_tickets():
    """View all support tickets."""
    ensure_tables()
    return render_template("tickets.html", tickets=_all_tickets(), statuses=TICKET_STATUSES)


@app.route("/tickets/<int:ticket_id>")
def ticket_detail(ticket_id):
    """Select a ticket and view its messages."""
    tickets = lakebase.run_query(
        """
        SELECT ticket_id, title, status, created_by, created_at
        FROM tickets
        WHERE ticket_id = %s
        """,
        (ticket_id,),
    )
    if not tickets:
        abort(404)
    messages = lakebase.run_query(
        """
        SELECT message_id, message_text, author, created_at
        FROM ticket_messages
        WHERE ticket_id = %s
        ORDER BY created_at ASC
        """,
        (ticket_id,),
    )
    return render_template(
        "ticket_detail.html",
        ticket=tickets[0],
        messages=messages,
        statuses=TICKET_STATUSES,
    )


@app.route("/tickets", methods=["POST"])
def create_ticket():
    """Create a new ticket (always starts as 'open')."""
    title = (request.form.get("title") or "").strip()
    if not title:
        return render_template(
            "tickets.html",
            tickets=_all_tickets(),
            statuses=TICKET_STATUSES,
            error="Title is required.",
        ), 400
    lakebase.run_write(
        "INSERT INTO tickets (title, status, created_by) VALUES (%s, %s, %s)",
        (title, "open", _current_user_email()),
    )
    return redirect(url_for("list_tickets"))


@app.route("/tickets/<int:ticket_id>/messages", methods=["POST"])
def add_message(ticket_id):
    """Add a message to an existing ticket."""
    message_text = (request.form.get("message_text") or "").strip()
    if message_text:
        lakebase.run_write(
            "INSERT INTO ticket_messages (ticket_id, message_text, author) VALUES (%s, %s, %s)",
            (ticket_id, message_text, _current_user_email()),
        )
    return redirect(url_for("ticket_detail", ticket_id=ticket_id))


@app.route("/tickets/<int:ticket_id>/status", methods=["POST"])
def update_status(ticket_id):
    """Update a ticket's status."""
    status = request.form.get("status")
    if status in TICKET_STATUSES:
        lakebase.run_write(
            "UPDATE tickets SET status = %s WHERE ticket_id = %s",
            (status, ticket_id),
        )
    return redirect(url_for("ticket_detail", ticket_id=ticket_id))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
