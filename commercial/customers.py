"""Branch-scoped enrollment, credential presentation and verified visits."""

import hashlib
import json
import secrets
import sqlite3
import time
import unicodedata

from . import contact_preferences, portal_access, private_photo, private_profile
from .customer_inputs import (
    Consent,
    Counter,
    Edit,
    Enroll,
    History,
    Lifecycle,
    Lookup,
    Read,
    Search,
    Visit,
    Write,
)
from .loyalty import Loyalty
from .private_crypto import unlink_encrypted_blob
from .service import Refusal, Service, Session
from .store import Row, Store

_PROFILE = """id,name,language,created,version,active,visits,
              digest IS NOT NULL AS credential,count,last,
              EXISTS(SELECT 1 FROM portal_request WHERE customer_id=customer.id) AS closure_requested"""
_SCOPE = "organization_id=? AND branch_id=?"


def now() -> int:
    """Use server time for confirmation and receipt-independent suppression."""
    return int(time.time())


def _normalize(value: str) -> str:
    return unicodedata.normalize("NFC", value.strip()).casefold()


def _digest(code: str) -> str:
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def _profile(row: sqlite3.Row) -> Row:
    return {
        **dict(row),
        **{
            key: bool(row[key])
            for key in ("visits", "active", "credential", "closure_requested")
        },
    }


class Registry:
    """Run a single request inside a serialized transaction including access audit."""

    def __init__(
        self, store: Store, actor: Row, body: Read | Write, portal: bool = False
    ):
        self.portal = portal
        self.visibility = "" if actor["role"] == "owner" else " AND active=1"
        self.conn = store.conn
        self.actor = actor
        self.unlinked_photos: list[str] = []
        org = actor["organization_id"]
        branch = body.branch_id
        self.scope = (org, branch)
        self.register = body.register_id if isinstance(body, Counter) else None
        if (
            actor["branch_id"]
            and actor["branch_id"] != branch
            or actor["role"] == "cashier"
            and not self.register
            or body.action in ("erase", "export")
            and actor["role"] != "owner"
        ):
            raise Refusal(403, "forbidden")
        if not store.find("branches", org, branch):
            raise Refusal(404, "not_found")
        if self.register:
            register = store.find("registers", org, self.register)
            if not register or register["branch_id"] != branch:
                raise Refusal(403, "forbidden")

    def _get(self, body: Lookup | Visit | History | Edit | Consent | Lifecycle) -> Row:
        presented = isinstance(body, (Lookup, Visit))
        condition = "digest=? AND active=1" if presented else "id=?"
        value = _digest(body.code) if isinstance(body, (Lookup, Visit)) else body.id
        if self.portal and isinstance(body, (Lookup, Visit)):
            dynamic = portal_access.resolve(self.conn, *self.scope, body.code)
            if dynamic:
                condition, value = "id=? AND active=1", dynamic
        if body.action not in {"history", "export", "close", "erase"}:
            condition += " AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=customer.id)"
        row = self.conn.execute(
            f"SELECT {_PROFILE} FROM customer WHERE {_SCOPE} AND {condition}{self.visibility}",
            (*self.scope, value),
        ).fetchone()
        if not row:
            raise Refusal(404, "not_found")
        return _profile(row)

    def _search(self, body: Search) -> Row:
        prefix = _normalize(body.prefix)
        start = prefix
        if body.cursor:
            row = self.conn.execute(
                f"SELECT sort_key FROM customer WHERE {_SCOPE}{self.visibility} AND id=?",
                (*self.scope, body.cursor),
            ).fetchone()
            if not row or not row[0].startswith(prefix):
                raise Refusal(409, "conflict")
            start = row[0]
        rows = self.conn.execute(
            f"""SELECT id,name,created,active FROM customer WHERE {_SCOPE}{self.visibility}
            AND (sort_key,id)>(?,?) AND sort_key<? ORDER BY sort_key,id LIMIT 26""",
            (*self.scope, start, body.cursor or "", prefix + chr(0x10FFFF)),
        ).fetchall()
        return dict(
            items=[dict(r, active=bool(r["active"])) for r in rows[:25]],
            next=rows[24]["id"] if len(rows) > 25 else None,
        )

    def read(self, body: Read) -> Row:
        """Limit credential previews and paginate both directory and rights data."""
        if isinstance(body, Search):
            return self._search(body)
        profile = self._get(body)
        if isinstance(body, Lookup):
            return {k: profile[k] for k in ("id", "name", "version", "visits")}
        rows = self.conn.execute(
            f"""SELECT seq,action,ts,actor_id,register_id,notice,decision
            FROM customer_event WHERE {_SCOPE} AND customer_id=? AND seq<?
            AND (? OR notice IS NOT 'simulation-v1')
            ORDER BY seq DESC LIMIT 101""",
            (
                *self.scope,
                body.id,
                body.before or 2**63 - 1,
                self.actor["role"] != "admin",
            ),
        ).fetchall()
        items = [dict(r) for r in rows[:100]]
        for item in items:
            if body.action == "export":
                del item["actor_id"], item["register_id"]
            if item["decision"] is not None:
                item["decision"] = bool(item["decision"])
        return dict(
            profile=profile,
            items=items,
            next=items[-1]["seq"] if len(rows) > 100 else None,
        )

    def write(self, body: Write) -> Row:
        """Commit an event and its current state together under the writer lock."""
        ts = now()
        code = (
            secrets.token_hex(16).upper()
            if body.action in ("enroll", "issue")
            else None
        )
        digest = _digest(code) if code else None
        events: list[tuple[str, str | None, bool | None]] = []
        if isinstance(body, Enroll):
            target = secrets.token_hex(16)
            version = 1
            self.conn.execute(
                """INSERT INTO customer
                (organization_id,branch_id,id,name,sort_key,language,created,visits,digest)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    *self.scope,
                    target,
                    body.name,
                    _normalize(body.name),
                    body.language,
                    ts,
                    body.visits,
                    digest,
                ),
            )
            events = [
                ("registry", "registry-v1", True),
                ("consent", "visits-v1", body.visits),
            ]
        else:
            current = self._get(body)
            target = current["id"]
            if body.version != current["version"]:
                raise Refusal(409, "stale_version")
            version = body.version + 1
            if not current["active"] and body.action != "erase":
                raise Refusal(409, "conflict")
            if body.action == "erase":
                if current["active"]:
                    raise Refusal(409, "conflict")
                erased_photo = private_photo.lookup_photo_id(
                    self.conn, *self.scope, target
                )
                if erased_photo:
                    self.unlinked_photos.append(erased_photo)
                self.conn.execute(
                    f"DELETE FROM customer WHERE {_SCOPE} AND id=?",
                    (*self.scope, target),
                )
                return dict(id=target, version=version)
            changes: Row = {"version": version}
            events = [(body.action, None, None)]
            if isinstance(body, Visit):
                if not current["visits"] or (
                    current["last"] is not None and ts - current["last"] < 300
                ):
                    raise Refusal(409, "conflict")
                changes.update(last=ts, count=current["count"] + 1)
            elif isinstance(body, Edit):
                changes.update(
                    name=body.name,
                    language=body.language,
                    sort_key=_normalize(body.name),
                )
            elif isinstance(body, Consent):
                changes.update(visits=body.visits)
                events = [("consent", "visits-v1", body.visits)]
            elif body.action == "close":
                changes.update(active=False, visits=False, digest=None)
                events = [
                    ("registry", "registry-v1", False),
                    ("consent", "visits-v1", False),
                ]
                private_profile.purge_on_close(
                    self.conn,
                    *self.scope,
                    target,
                    actor_kind="owner" if self.actor["role"] == "owner" else "staff",
                    actor_id=str(self.actor["id"]),
                )
                closed_photo = private_photo.purge_on_close(
                    self.conn,
                    *self.scope,
                    target,
                    actor_kind="owner" if self.actor["role"] == "owner" else "staff",
                    actor_id=str(self.actor["id"]),
                )
                if closed_photo:
                    self.unlinked_photos.append(closed_photo)
                contact_preferences.purge_on_close(
                    self.conn,
                    *self.scope,
                    target,
                    actor_kind="owner" if self.actor["role"] == "owner" else "staff",
                    actor_id=str(self.actor["id"]),
                )
            else:
                changes.update(digest=digest)
            columns = ",".join(f"{column}=?" for column in changes)
            self.conn.execute(
                f"UPDATE customer SET {columns} WHERE {_SCOPE} AND id=?",
                (*changes.values(), *self.scope, target),
            )
        for seq, (action, notice, decision) in enumerate(events, start=version * 2):
            self.conn.execute(
                """INSERT INTO customer_event
                (organization_id,branch_id,customer_id,seq,action,ts,actor_id,register_id,notice,decision)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    *self.scope,
                    target,
                    seq,
                    action,
                    ts,
                    self.actor["id"],
                    self.register,
                    notice,
                    decision,
                ),
            )
        result: Row = dict(id=target, version=version)
        if code:
            result["code"] = code
        return result


def execute(
    service: Service, session: Session, body: Read | Write, key: str | None = None
) -> Row:
    """Authenticate before receipt replay and never persist a credential response."""
    if not service.settings.customers:
        raise Refusal(403, "forbidden")
    unlinked_photos: list[str] = []
    with service.store(write=True) as store:
        actor = service.actor(store, session, write=True)
        registry = Registry(store, actor, body, bool(service.settings.portal_origin))
        if isinstance(body, (Search, History, Lookup)):
            result = registry.read(body)
        else:
            if not key:
                raise Refusal(422, "invalid_input")
            fingerprint = service.customer_fingerprint(body)
            receipt = store.previous(actor, key)
            if receipt:
                if receipt["fingerprint"] != fingerprint:
                    raise Refusal(409, "conflict")
                return dict(json.loads(receipt["result"]))
            if isinstance(body, Lifecycle) and body.action == "close":
                Loyalty(
                    store.conn,
                    *registry.scope,
                    actor["id"],
                    now(),
                    secrets.token_hex(16),
                ).close(body.id)
            result = registry.write(body)
            unlinked_photos.extend(registry.unlinked_photos)
            if isinstance(body, Visit) and service.settings.sales:
                if store.conn.execute(
                    "SELECT 1 FROM sales_freeze WHERE organization_id=?",
                    (actor["organization_id"],),
                ).fetchone():
                    raise Refusal(409, "frozen")
                Loyalty(
                    store.conn,
                    *registry.scope,
                    actor["id"],
                    now(),
                    secrets.token_hex(16),
                ).visit(result["id"], result["version"] * 2)
            store.remember(
                actor,
                key,
                fingerprint,
                json.dumps({k: result[k] for k in ("id", "version")}),
            )
        # Keep the immutable staff log branch-level. Subject-level changes
        # belong in the erasable customer timeline.
        store.audit(actor, "customer." + body.action, body.branch_id, body.branch_id)
    for photo_id in unlinked_photos:
        unlink_encrypted_blob(service.settings.private_photos_dir, photo_id)
    return result
