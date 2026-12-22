"""
Integration tests for the support-ticket app against a REAL Lakebase
database - the dev branch, so production data is never touched.

They exercise the same Flask routes a browser would, but every read and
write really goes to Lakebase via lakebase.py, so assertions verify the
data actually persisted in Postgres, including after "refreshing" the app.

Setup (pick one):
    A. Secret (recommended - no raw URL in shell history; the
       lakebase-url-dev secret points at the dev branch):
         LAKEBASE_SECRET_KEY=lakebase-url-dev \
           python -m pytest test_app_integration.py -v
       (needs your normal Databricks CLI / SDK login so lakebase.py can
       read the secret)
    B. Raw connection URL:
         export LAKEBASE_URL="postgresql://<role>:<password>@ep-cool-dust-d8bj1872.database.us-east-2.cloud.databricks.com/databricks_postgres?sslmode=require"
         python -m pytest test_app_integration.py -v

Skipped automatically in unit mode (neither option configured).
"""

import os
import uuid

import pytest

import lakebase
import app as ticket_app
from conftest import is_integration_run

pytestmark = pytest.mark.skipif(
    not is_integration_run(),
    reason="integration mode not enabled - set LAKEBASE_SECRET_KEY=lakebase-url-dev (or LAKEBASE_URL) and run again",
)


@pytest.fixture(scope="module")
def client():
    ticket_app.app.config["TESTING"] = True
    with ticket_app.app.test_client() as c:
        c.get("/")  # triggers ensure_tables() before any test data
        yield c


@pytest.fixture()
def marker():
    """Unique marker used as the test ticket's title, so rows can be
    verified precisely and cleaned up without touching other data."""
    return f"IT-TEST-{uuid.uuid4().hex[:8]}"


def _cleanup(title):
    # The FK has ON DELETE CASCADE, so messages go with the ticket.
    lakebase.run_write("DELETE FROM tickets WHERE title = %s", (title,))


def test_full_lifecycle(client, marker):
    try:
        # 1. Existing tickets load from Lakebase - every existing ticket
        #    title in the database appears on the list page.
        existing_titles = lakebase.run_query(
            "SELECT title FROM tickets ORDER BY ticket_id"
        )
        listing = client.get("/").get_data(as_text=True)
        assert len(existing_titles) >= 1, "expected the sample tickets to exist"
        for row in existing_titles:
            assert row["title"] in listing

        # 2. A new ticket can be created.
        resp = client.post(
            "/tickets",
            data={"title": marker},
            headers={"X-Forwarded-Email": "integration-test@corp.com"},
        )
        assert resp.status_code == 302
        rows = lakebase.run_query(
            "SELECT ticket_id, status, created_by FROM tickets WHERE title = %s",
            (marker,),
        )
        assert len(rows) == 1
        ticket_id = rows[0]["ticket_id"]
        assert rows[0]["status"] == "open"
        assert rows[0]["created_by"] == "integration-test@corp.com"

        # 3. A message can be added.
        resp = client.post(
            f"/tickets/{ticket_id}/messages",
            data={"message_text": "First integration message"},
            headers={"X-Forwarded-Email": "integration-test@corp.com"},
        )
        assert resp.status_code == 302
        msg_rows = lakebase.run_query(
            "SELECT message_text, author FROM ticket_messages WHERE ticket_id = %s",
            (ticket_id,),
        )
        assert [m["message_text"] for m in msg_rows] == ["First integration message"]
        assert msg_rows[0]["author"] == "integration-test@corp.com"

        # 4. A ticket's status can be updated.
        resp = client.post(f"/tickets/{ticket_id}/status", data={"status": "resolved"})
        assert resp.status_code == 302
        rows = lakebase.run_query(
            "SELECT status FROM tickets WHERE ticket_id = %s", (ticket_id,)
        )
        assert rows[0]["status"] == "resolved"

        # 5. Changes remain after "refreshing the app": brand-new GET
        #    requests (like a browser reload) still show everything.
        listing = client.get("/").get_data(as_text=True)
        assert marker in listing

        detail = client.get(f"/tickets/{ticket_id}").get_data(as_text=True)
        assert "First integration message" in detail
        assert '<option value="resolved" selected>resolved</option>' in detail
    finally:
        _cleanup(marker)
