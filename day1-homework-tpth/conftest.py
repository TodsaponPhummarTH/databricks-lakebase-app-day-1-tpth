"""
Shared pytest configuration.

Importing app.py (-> lakebase.py -> databricks.sdk.WorkspaceClient) needs
auth configuration to exist even when every Databricks call is mocked, so
dummy values are set BEFORE anything imports the app. Unit tests never
reach the network or the database; integration tests point lakebase at
the dev branch either via LAKEBASE_URL or by overriding
LAKEBASE_SECRET_KEY to the dev secret (lakebase-url-dev).
"""

import os
import sys
import types

os.environ.setdefault("DATABRICKS_HOST", "https://unit-tests.invalid")
os.environ.setdefault("DATABRICKS_TOKEN", "dummy-token-for-unit-tests")

DEFAULT_SECRET_KEY = "lakebase-url"  # production secret key used by the deployed app


def is_integration_run() -> bool:
    """True when the suite should run against a real Lakebase dev branch:
    either an explicit LAKEBASE_URL, or a non-default LAKEBASE_SECRET_KEY
    (e.g. lakebase-url-dev) that lakebase.py resolves from the secret scope."""
    if os.environ.get("LAKEBASE_URL"):
        return True
    key = os.environ.get("LAKEBASE_SECRET_KEY", DEFAULT_SECRET_KEY)
    return key != DEFAULT_SECRET_KEY


def _install_psycopg2_stub_for_unit_tests():
    """
    Unit tests never connect to Postgres - lakebase.run_query and
    lakebase.run_write are monkeypatched with an in-memory fake - so the
    psycopg2 driver is never actually used. Stub it whenever we are NOT
    running integration tests. That makes unit tests runnable on any
    machine, including CI images without the binary driver.
    """
    if is_integration_run():
        return  # integration run: the real driver is required
    psycopg2_stub = types.ModuleType("psycopg2")
    extras_stub = types.ModuleType("psycopg2.extras")
    extras_stub.RealDictCursor = object()
    psycopg2_stub.extras = extras_stub
    psycopg2_stub.connect = lambda *a, **k: None
    sys.modules["psycopg2"] = psycopg2_stub
    sys.modules["psycopg2.extras"] = extras_stub


_install_psycopg2_stub_for_unit_tests()
