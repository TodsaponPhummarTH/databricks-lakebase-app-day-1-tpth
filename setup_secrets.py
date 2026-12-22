"""
One-time setup script: creates the Databricks secret scope and stores the
Massive API key. Run this locally (with the Databricks CLI configured) or
from a notebook - never commit the resulting secret value anywhere.

Usage:
    python setup_secrets.py
"""
import base64
import getpass

from databricks.sdk import WorkspaceClient
from databricks.sdk.service import workspace

w = WorkspaceClient()


def _ensure_scope(scope: str):
    """Create the scope only if it doesn't already exist, so re-running this
    script doesn't fail with RESOURCE_ALREADY_EXISTS."""
    if scope not in {s.name for s in w.secrets.list_scopes()}:
        w.secrets.create_scope(scope=scope)


def _prompt_nonempty(prompt: str) -> str:
    """Reject an empty paste immediately - getpass happily accepts a bare
    Enter, which is how a blank API key got stored last time."""
    value = getpass.getpass(prompt).strip()
    while not value:
        print("Nothing was entered - please paste a real value.")
        value = getpass.getpass(prompt).strip()
    return value


def _verify_secret(scope: str, key: str, startswith: tuple[str, ...] = ()) -> None:
    """Read the secret back after storing and confirm it has a real value."""
    secret = w.secrets.get_secret(scope=scope, key=key)
    value = base64.b64decode(secret.value).decode("utf-8") if secret.value else ""
    if not value:
        raise SystemExit(
            f"VERIFICATION FAILED: {scope}/{key} stored an EMPTY value. "
            "Re-run this script and paste a real value."
        )
    if startswith and not value.startswith(startswith):
        raise SystemExit(
            f"VERIFICATION FAILED: {scope}/{key} should start with "
            f"{' or '.join(startswith)}, but it does not. Re-run this script "
            "and paste the full URL."
        )
    print(f"OK: {scope}/{key} stored and verified (length {len(value)}).")


_ensure_scope("massive")
w.secrets.put_secret(
    scope="massive",
    key="api-key",
    string_value=_prompt_nonempty("Paste your Massive API key: ")
)
_verify_secret("massive", "api-key")

_ensure_scope("database")
w.secrets.put_secret(
    scope="database",
    key="lakebase-url",
    string_value=_prompt_nonempty("Paste your Lakebase URL: ")
)
_verify_secret("database", "lakebase-url", startswith=("postgresql://", "postgres://"))


w.secrets.put_acl(
    scope="database",
    principal="users",
    permission=workspace.AclPermission.READ,
)

w.secrets.put_acl(
    scope="massive",
    principal="users",
    permission=workspace.AclPermission.READ,
)
