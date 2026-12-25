"""Scoped data access. Identifiers come from closed mappings, values are bound."""

import sqlite3
import time
from collections.abc import Iterable
from typing import Any
from uuid import uuid4

Row = dict[str, Any]
_COLUMNS = {
    "businesses": "id,organization_id,name,version",
    "branches": "id,organization_id,name,business_id,version",
    "installations": "id,organization_id,name,branch_id,version",
    "registers": "id,organization_id,name,branch_id,version",
    "users": "id,organization_id,username,role,branch_id,active,version,presale",
    "audit": "seq,actor_id,action,resource_id,ts,request_id,branch_id",
    "organizations": "id,name,timezone,currency,version",
}
_TABLES = {name: name for name in _COLUMNS}


def _public(row: sqlite3.Row) -> Row:
    result = dict(row)
    if result.pop("presale", False):
        result["role"] = "seller"
    if "active" in result:
        result["active"] = bool(result["active"])
    return result


class Store:
    """Run all reads and writes inside the caller's transaction."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def empty(self) -> bool:
        """Check whether first-owner enrollment is still possible."""
        return (
            self.conn.execute("SELECT 1 FROM organizations LIMIT 1").fetchone() is None
        )

    def provision(self, name: str, username: str, password_hash: str) -> str:
        """Insert the initial organization and owner atomically."""
        org = uuid4().hex
        self.conn.execute(
            "INSERT INTO organizations(id,name) VALUES (?,?)", (org, name)
        )
        self.insert(
            "users",
            org,
            {"username": username, "password_hash": password_hash, "role": "owner"},
        )
        return org

    def credentials(self, org: str, username: str) -> Row | None:
        """Read private credentials solely for password verification."""
        row = self.conn.execute(
            "SELECT * FROM users WHERE organization_id=? AND username=? AND active=1",
            (org, username),
        ).fetchone()
        return dict(row) if row else None

    def session(self, token_hash: str) -> Row | None:
        """Read effective grants again on every request."""
        row = self.conn.execute(
            """SELECT u.id,u.organization_id,u.username,u.role,u.presale,u.branch_id,u.version
            FROM sessions s JOIN users u ON s.organization_id=u.organization_id AND s.user_id=u.id
            WHERE s.id=? AND s.expires>? AND u.active=1""",
            (token_hash, int(time.time())),
        ).fetchone()
        return _public(row) if row else None

    def start_session(self, user: Row, token_hash: str, seconds: int) -> None:
        """Bound concurrent sessions per user and amortize expiry cleanup."""
        now = int(time.time())
        self.conn.execute(
            "DELETE FROM sessions WHERE id IN (SELECT id FROM sessions WHERE expires<=? LIMIT 100)",
            (now,),
        )
        self.conn.execute(
            """DELETE FROM sessions WHERE id IN
            (SELECT id FROM sessions WHERE organization_id=? AND user_id=? ORDER BY expires DESC LIMIT -1 OFFSET 4)""",
            (user["organization_id"], user["id"]),
        )
        self.conn.execute(
            "INSERT INTO sessions(id,organization_id,user_id,expires) VALUES (?,?,?,?)",
            (token_hash, user["organization_id"], user["id"], now + seconds),
        )

    def end_session(self, token_hash: str) -> None:
        """Revoke a session immediately."""
        self.conn.execute("DELETE FROM sessions WHERE id=?", (token_hash,))

    def usernames(self, org: str, ids: Iterable[str]) -> dict[str, str]:
        """Resolve staff usernames for explicit IDs already within org scope."""
        unique = sorted({uid for uid in ids if uid})
        if not unique:
            return {}
        marks = ",".join("?" for _ in unique)
        rows = self.conn.execute(
            f"SELECT id,username FROM users WHERE organization_id=? AND id IN ({marks})",
            (org, *unique),
        ).fetchall()
        return {str(row["id"]): str(row["username"]) for row in rows}

    def audit(
        self, actor: Row, action: str, target: str, branch: str | None = None
    ) -> None:
        """Append minimal metadata without credentials or request payloads."""
        self.conn.execute(
            """INSERT INTO audit(seq,branch_seq,organization_id,actor_id,branch_id,action,resource_id,ts,request_id)
            VALUES (
                (SELECT COALESCE(max(seq),0)+1 FROM audit WHERE organization_id=?),
                CASE WHEN ? IS NOT NULL THEN (
                    SELECT COALESCE(max(branch_seq),0)+1 FROM audit WHERE organization_id=? AND branch_id=?
                ) END,?,?,?,?,?,?,?)""",
            (
                actor["organization_id"],
                branch,
                actor["organization_id"],
                branch,
                actor["organization_id"],
                actor["id"],
                branch,
                action,
                target,
                int(time.time()),
                uuid4().hex,
            ),
        )

    def find(self, table: str, org: str, target: str) -> Row | None:
        """Resolve an administrative resource inside one organization."""
        table = _TABLES[table]
        where = "id=?" if table == "organizations" else "organization_id=? AND id=?"
        args = (org,) if table == "organizations" else (org, target)
        row = self.conn.execute(
            f"SELECT {_COLUMNS[table]} FROM {table} WHERE {where}", args
        ).fetchone()
        return _public(row) if row else None

    def page(self, table: str, actor: Row, cursor: str | int, limit: int) -> Row:
        """Keyset pagination with scope applied before limiting results."""
        table = _TABLES[table]
        org = actor["organization_id"]
        branch = actor["branch_id"]
        where = ["organization_id=?"]
        params: list[Any] = [org]
        if branch:
            if table == "businesses":
                where.append(
                    "id=(SELECT business_id FROM branches WHERE organization_id=? AND id=?)"
                )
                params.extend([org, branch])
            else:
                where.append("id=?" if table == "branches" else "branch_id=?")
                params.append(branch)
        if table == "users" and actor["role"] == "admin":
            where.append("role IN ('manager','cashier')")
        key, op, order = (
            ("seq", "<", "DESC") if table == "audit" else ("id", ">", "ASC")
        )
        columns = _COLUMNS[table]
        # Indexed lookups keep the page bounded and avoid per-row HTTP requests.
        if table in {"users", "audit", "registers", "installations"}:
            columns += f""",(SELECT name FROM branches AS b
                WHERE b.organization_id={table}.organization_id AND b.id={table}.branch_id) AS branch_name"""
        if table == "branches":
            columns += """,(SELECT name FROM businesses AS b
                WHERE b.organization_id=branches.organization_id AND b.id=branches.business_id) AS business_name"""
        if table == "audit":
            columns += """,(SELECT username FROM users AS u
                WHERE u.organization_id=audit.organization_id AND u.id=audit.actor_id) AS actor_name"""
        if table == "audit" and branch:
            key = "branch_seq"
            columns = columns.replace("seq,", "branch_seq AS seq,")
        where.append(f"{key}{op}?")
        params.extend([cursor, limit + 1])
        rows = self.conn.execute(
            f"SELECT {columns} FROM {table} WHERE {' AND '.join(where)} ORDER BY {key} {order} LIMIT ?",
            params,
        ).fetchall()
        return {
            "items": [_public(row) for row in rows[:limit]],
            "next_cursor": str(rows[limit - 1]["seq" if table == "audit" else "id"])
            if len(rows) > limit
            else None,
        }

    def insert(self, table: str, org: str, fields: Row) -> Row:
        """Insert validated fields and return only public columns."""
        table = _TABLES[table]
        values = {"id": uuid4().hex, "organization_id": org, **fields}
        columns = _columns(values)
        marks = ",".join("?" for _ in values)
        row = self.conn.execute(
            f"INSERT INTO {table} ({','.join(columns)}) VALUES ({marks}) RETURNING {_COLUMNS[table]}",
            tuple(values.values()),
        ).fetchone()
        return _public(row)

    def update(
        self, table: str, org: str, target: str, version: int, fields: Row
    ) -> Row | None:
        """Compare and increment version, revoking sessions on grant changes."""
        table = _TABLES[table]
        columns = ",".join(f"{col}=?" for col in _columns(fields))
        where = "id=?" if table == "organizations" else "organization_id=? AND id=?"
        ids = (org,) if table == "organizations" else (org, target)
        row = self.conn.execute(
            f"UPDATE {table} SET {columns},version=version+1 WHERE {where} AND version=? RETURNING {_COLUMNS[table]}",
            (*fields.values(), *ids, version),
        ).fetchone()
        if row and table == "users":
            self.conn.execute(
                "DELETE FROM sessions WHERE organization_id=? AND user_id=?",
                (org, target),
            )
            self.conn.execute(
                "DELETE FROM commands WHERE organization_id=? AND user_id=?",
                (org, target),
            )
        return _public(row) if row else None

    def previous(self, actor: Row, key: str) -> Row | None:
        """Look up a command within its actor's scope."""
        row = self.conn.execute(
            "SELECT fingerprint,result FROM commands WHERE organization_id=? AND user_id=? AND key=?",
            (actor["organization_id"], actor["id"], key),
        ).fetchone()

        return dict(row) if row else None

    def remember(self, actor: Row, key: str, fingerprint: str, result: str) -> None:
        """Retain administrative retry receipts for at least one day."""
        now = int(time.time())
        self.conn.execute(
            "DELETE FROM commands WHERE rowid IN (SELECT rowid FROM commands WHERE ts<? LIMIT 100)",
            (now - 86400,),
        )
        self.conn.execute(
            "INSERT INTO commands(organization_id,user_id,key,fingerprint,result,ts) VALUES (?,?,?,?,?,?)",
            (actor["organization_id"], actor["id"], key, fingerprint, result, now),
        )

    def enabled(self, org: str, installation: str, source: str) -> bool:
        """Check durable owner authorization for the configured source."""
        return (
            self.conn.execute(
                "SELECT 1 FROM integration WHERE organization_id=? AND installation_id=? AND enabled=1 AND source=?",
                (org, installation, source),
            ).fetchone()
            is not None
        )

    def set_enabled(
        self, org: str, installation: str, source: str, enabled: bool
    ) -> None:
        """Record owner authorization inside the command transaction."""
        self.conn.execute(
            """INSERT INTO integration(organization_id,installation_id,source,enabled) VALUES (?,?,?,?)
            ON CONFLICT(organization_id,installation_id) DO UPDATE SET source=excluded.source,enabled=excluded.enabled""",
            (org, installation, source, enabled),
        )


def _columns(fields: Row) -> list[str]:
    allowed = {
        "id",
        "organization_id",
        "name",
        "username",
        "password_hash",
        "role",
        "presale",
        "active",
        "business_id",
        "branch_id",
        "currency",
        "timezone",
    }
    if not fields.keys() <= allowed:
        raise ValueError("Invalid storage field")
    return list(fields)
