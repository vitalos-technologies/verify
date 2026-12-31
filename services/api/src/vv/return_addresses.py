"""Return addresses: where an applicant may go back to at the end (IMP-23).

A customer registers each address first. A verification must name one of them exactly, so a request can never
send a person to another place. The address carries no result: the customer asks the API.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from vv.errors import ApiError, conflict, not_found
from vv.ids import new_id

MAX_ACTIVE = 20
_LOCAL_HOSTS = {"localhost", "127.0.0.1"}
_HOST = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*")
_SAFE_PATH = re.compile(r"[A-Za-z0-9._~!$&'()*+,;=:@%/-]*")


def validate(url: str, *, allow_local: bool) -> str:
    bad = ApiError(422, "return_url_invalid", "Use a plain https address without a user name, query or fragment.")
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        raise bad from None
    local = allow_local and parts.scheme == "http" and host in _LOCAL_HOSTS
    if (len(url) > 500 or parts.geturl() != url or (parts.scheme != "https" and not local)
            or any(c in url for c in "?#")
            or not _HOST.fullmatch(host) or not _SAFE_PATH.fullmatch(parts.path)
            or parts.netloc != host + (f":{port}" if port is not None else "")):
        raise bad
    return url


def _view(r: dict) -> dict:
    return {"id": r["id"], "url": r["url"], "name": r["name"],
            "created_at": r["created_at"].strftime("%Y-%m-%dT%H:%M:%SZ")}


def create(conn, tenant_id: str, actor_id: str, url: str, name: str, *, allow_local: bool) -> dict:
    validate(url, allow_local=allow_local)
    name = name.strip()
    if not name or not name.isprintable():
        raise ApiError(422, "return_name_invalid", "Give the address a short name that people will recognise.")
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('vv_return:' || %s))", (tenant_id,))
    active = list(conn.execute("SELECT url FROM return_addresses WHERE tenant_id = %s AND disabled_at IS NULL",
                               (tenant_id,)))
    if any(r["url"] == url for r in active):
        raise conflict("return_url_exists", "This address is already registered.")
    if len(active) >= MAX_ACTIVE:
        raise conflict("return_url_limit", f"At most {MAX_ACTIVE} addresses can be registered.")
    return _view(conn.execute(
        "INSERT INTO return_addresses (tenant_id, id, url, name, created_by) VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (tenant_id, new_id("ret"), url, name, actor_id)).fetchone())


def list_active(conn, tenant_id: str) -> dict:
    return {"items": [_view(r) for r in conn.execute(
        "SELECT * FROM return_addresses WHERE tenant_id = %s AND disabled_at IS NULL ORDER BY created_at, id",
        (tenant_id,))]}


def disable(conn, tenant_id: str, address_id: str) -> None:
    if conn.execute("UPDATE return_addresses SET disabled_at = now() WHERE tenant_id = %s AND id = %s "
                    "AND disabled_at IS NULL RETURNING id", (tenant_id, address_id)).fetchone() is None:
        raise not_found()


def resolve(conn, tenant_id: str, url: str) -> str:
    row = conn.execute("SELECT id FROM return_addresses WHERE tenant_id = %s AND url = %s AND disabled_at IS NULL",
                       (tenant_id, url)).fetchone()
    if row is None:
        raise ApiError(422, "return_url_not_registered", "Register this return address before you use it.")
    return row["id"]


def for_applicant(conn, tenant_id: str, address_id: str | None) -> dict | None:
    if address_id is None:
        return None
    row = conn.execute("SELECT name, url FROM return_addresses WHERE tenant_id = %s AND id = %s "
                       "AND disabled_at IS NULL", (tenant_id, address_id)).fetchone()
    return dict(row) if row else None
