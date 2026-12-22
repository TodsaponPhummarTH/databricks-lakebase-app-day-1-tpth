"""
Unit tests for the support-ticket app: every flow goes through the real
Flask routes, but Lakebase is replaced by an in-memory fake that mimics
the SQL semantics of lakebase.run_query / run_write. No network, no
database - and because the fake REMEMBERS writes, these tests also verify
persistence ("changes remain after refreshing the app").

Run:  python -m pytest test_app_unit.py -v
"""

from datetime import datetime, timezone

import pytest

import lakebase
import app as ticket_app

SEED_TICKETS = [
    {
        "ticket_id": 7,
        "title": "Cannot log in to the dashboard",
        "status": "open",
        "created_by": "alice@corp.com",
        "created_at": datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc),
    },
    {
        "ticket_id": 8,
        "title": "Report export returns empty file",
        "status": "in_progress",
        "created_by": "bob@corp.com",
        "created_at": datetime(2026, 12, 22, 12, 10, tzinfo=timezone.utc),
    },
]


class FakeLakebase:
    """In-memory stand-in for Lakebase Postgres: implements just enough
    SQL semantics (INSERT / UPDATE / SELECT on tickets + ticket_messages)
    for the app's flows, and keeps state between requests like a real
    database would."""

    def __init__(self):
        self.tickets = [dict(t) for t in SEED_TICKETS]
        self.messages = []
        self._next_ticket_id = max(t["ticket_id"] for t in self.tickets) + 1
        self._next_message_id = 101

    # ---- reads --------------------------------------------------------
    def run_query(self, sql, params=None):
        flat = " ".join(sql.split()).lower()
        if "from ticket_messages" in flat:
            tid = params[0]
            return [m for m in self.messages if m["ticket_id"] == tid]
        if "from tickets" in flat and "where ticket_id = %s" in flat:
            tid = params[0]
            return [t for t in self.tickets if t["ticket_id"] == tid]
        # _all_tickets() join query
        rows = []
        for t in self.tickets:
            row = dict(t)
            row["message_count"] = len(
                [m for m in self.messages if m["ticket_id"] == t["ticket_id"]]
            )
            rows.append(row)
        return rows

    # ---- writes -------------------------------------------------------
    def run_write(self, sql, params=None):
        flat = " ".join(sql.split()).lower()
        if flat.startswith("create table"):
            return 0  # ensure_tables() - a no-op against the fake
        if "insert into tickets" in flat:
            title, status, created_by = params
            self.tickets.append(
                {
                    "ticket_id": self._next_ticket_id,
                    "title": title,
                    "status": status,
                    "created_by": created_by,
                    "created_at": datetime.now(timezone.utc),
                }
            )
            self._next_ticket_id += 1
            return 1
        if "insert into ticket_messages" in flat:
            ticket_id, message_text, author = params
            self.messages.append(
                {
                    "message_id": self._next_message_id,
                    "ticket_id": ticket_id,
                    "message_text": message_text,
                    "author": author,
                    "created_at": datetime.now(timezone.utc),
                }
            )
            self._next_message_id += 1
            return 1
        if "update tickets set status" in flat:
            status, ticket_id = params
            changed = 0
            for t in self.tickets:
                if t["ticket_id"] == ticket_id:
                    t["status"] = status
                    changed += 1
            return changed
        raise AssertionError(f"Unexpected SQL reached the fake: {sql!r}")


@pytest.fixture()
def fake():
    db = FakeLakebase()
    return db


@pytest.fixture()
def client(monkeypatch, fake):
    monkeypatch.setattr(lakebase, "run_query", fake.run_query)
    monkeypatch.setattr(lakebase, "run_write", fake.run_write)
    ticket_app.app.config["TESTING"] = True
    with ticket_app.app.test_client() as c:
        yield c


# 1. Existing tickets load from Lakebase --------------------------------------

def test_existing_tickets_load_from_lakebase(client):
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Cannot log in to the dashboard" in body
    assert "Report export returns empty file" in body
    # Both seeded statuses are rendered as badges
    assert "badge-open" in body
    assert "badge-in_progress" in body


def test_ticket_detail_shows_its_messages(client, fake):
    fake.messages.append(
        {
            "message_id": 101,
            "ticket_id": 7,
            "message_text": "I get a 401 error when logging in since this morning.",
            "author": "alice@corp.com",
            "created_at": datetime(2026, 12, 22, 12, 5, tzinfo=timezone.utc),
        }
    )
    resp = client.get("/tickets/7")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Cannot log in to the dashboard" in body
    assert "I get a 401 error when logging in since this morning." in body


# 2. A new ticket can be created ----------------------------------------------

def test_new_ticket_can_be_created(client):
    resp = client.post(
        "/tickets",
        data={"title": "Printer on fire"},
        headers={"X-Forwarded-Email": "carol@corp.com"},
    )
    assert resp.status_code == 302

    # The new ticket shows up on the list page
    body = client.get("/").get_data(as_text=True)
    assert "Printer on fire" in body


def test_new_ticket_requires_a_title(client, fake):
    resp = client.post(
        "/tickets",
        data={"title": "   "},
        headers={"X-Forwarded-Email": "carol@corp.com"},
    )
    assert resp.status_code == 400
    assert "Title is required." in resp.get_data(as_text=True)
    assert len(fake.tickets) == 2  # nothing was written


# 3. A message can be added -----------------------------------------------------

def test_message_can_be_added(client, fake):
    resp = client.post(
        "/tickets/7/messages",
        data={"message_text": "Still broken after retrying."},
        headers={"X-Forwarded-Email": "alice@corp.com"},
    )
    assert resp.status_code == 302

    # The message persisted in the fake store and shows on the detail page
    assert any(m["message_text"] == "Still broken after retrying." for m in fake.messages)
    detail = client.get("/tickets/7").get_data(as_text=True)
    assert "Still broken after retrying." in detail


# 4. A ticket's status can be updated ------------------------------------------

def test_ticket_status_can_be_updated(client, fake):
    resp = client.post("/tickets/7/status", data={"status": "resolved"})
    assert resp.status_code == 302

    # Persisted in the store ...
    assert [t for t in fake.tickets if t["ticket_id"] == 7][0]["status"] == "resolved"
    # ... and reflected on the detail page (the option is pre-selected)
    detail = client.get("/tickets/7").get_data(as_text=True)
    assert '<option value="resolved" selected>resolved</option>' in detail


def test_unknown_status_is_ignored(client, fake):
    before = [dict(t) for t in fake.tickets]
    resp = client.post("/tickets/7/status", data={"status": "bogus"})
    assert resp.status_code == 302
    assert fake.tickets == before  # no write happened


def test_unknown_ticket_is_404(client):
    assert client.get("/tickets/9999").status_code == 404


# 5. Changes remain after refreshing the app -----------------------------------

def test_changes_remain_after_refresh(monkeypatch, fake):
    # First "session": create a ticket, add a message, resolve it.
    monkeypatch.setattr(lakebase, "run_query", fake.run_query)
    monkeypatch.setattr(lakebase, "run_write", fake.run_write)
    ticket_app.app.config["TESTING"] = True
    with ticket_app.app.test_client() as first:
        first.post(
            "/tickets",
            data={"title": "Persistent ticket"},
            headers={"X-Forwarded-Email": "carol@corp.com"},
        )
        new_id = fake.tickets[-1]["ticket_id"]
        first.post(
            f"/tickets/{new_id}/messages",
            data={"message_text": "First message"},
            headers={"X-Forwarded-Email": "carol@corp.com"},
        )
        first.post(f"/tickets/{new_id}/status", data={"status": "resolved"})

    # Simulate a refresh / restart: a BRAND-NEW client against the same
    # Lakebase (the fake keeps its state, like the real database does).
    with ticket_app.app.test_client() as refreshed:
        listing = refreshed.get("/").get_data(as_text=True)
        assert "Persistent ticket" in listing

        detail = refreshed.get(f"/tickets/{new_id}").get_data(as_text=True)
        assert "Persistent ticket" in detail
        assert "First message" in detail
        assert "carol@corp.com" in detail
        assert '<option value="resolved" selected>resolved</option>' in detail
