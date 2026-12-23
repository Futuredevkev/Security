"""Local staff sessions and authorized commercial administration."""

import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

from . import Refusal as Refusal
from .db import Database
from .insights.access import Access, revise
from .insights.occupancy import Anchor, reconcile
from .models import EditUser, Input, Integration, Login, NewUser, Settings, Setup
from .store import Row, Store

read_interrupted: ContextVar[Callable[[], bool] | None] = ContextVar(
    "read_interrupted", default=None
)


@dataclass(frozen=True)
class Session:
    """Opaque browser token and proof for writes."""

    token: str
    csrf: str = ""


def password_hasher() -> PasswordHasher:
    """Use the same bounded Argon2id cost for enrollment and offline recovery."""
    return PasswordHasher(time_cost=3, memory_cost=32768, parallelism=1)


class Service:
    """Keep password work outside SQLite transactions and verify grants inside."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = Database(settings.database)
        self._secret = settings.secret.get_secret_value().encode()
        self._hasher = password_hasher()
        self._dummy = self._hasher.hash(secrets.token_urlsafe())
        self.source_id = (
            hashlib.sha256(settings.mqtt.model_dump_json().encode()).hexdigest()
            if settings.mqtt
            else ""
        )
        self._gate = threading.BoundedSemaphore(2)
        self._attempts: deque[float] = deque()
        self._lock = threading.Lock()

    @contextmanager
    def store(self, write: bool = False) -> Iterator[Store]:
        """Provide a transaction for one administrative operation."""
        with self.db.transaction(write=write) as conn:
            interrupted = read_interrupted.get()
            if interrupted:
                if interrupted():
                    raise Refusal(503, "unavailable")
                conn.set_progress_handler(interrupted, 5000)
            yield Store(conn)

    def _sign(self, data: bytes) -> str:
        return hmac.digest(self._secret, data, "sha256").hex()

    def session_hash(self, token: str) -> str:
        """Hash a staff session token into the storage key domain."""
        return self._sign(b"session:" + token.encode())

    def photo_fingerprint(self, token_hash: str, payload_hash: str) -> str:
        """Bind a staff photo upload receipt to its grant and payload digest."""
        return self._sign(f"photo:{token_hash}:{payload_hash}".encode())

    def customer_fingerprint(self, body: Input) -> str:
        """Bind customer receipts to the submitted fields without storing them."""
        # Preserve pre-order purchase fingerprints for retries after upgrade.
        omit = {k for k in ("order", "credit") if getattr(body, k, None) is None}
        return self._sign(b"customer:" + body.model_dump_json(exclude=omit).encode())

    @contextmanager
    def _password_work(self) -> Iterator[None]:
        with self._lock:
            now = time.monotonic()
            while self._attempts and self._attempts[0] <= now - 60:
                self._attempts.popleft()
            if len(
                self._attempts
            ) >= self.settings.auth_per_minute or not self._gate.acquire(
                blocking=False
            ):
                raise Refusal(429, "rate_limited")
            self._attempts.append(now)
        try:
            yield
        finally:
            self._gate.release()

    def actor(
        self,
        store: Store,
        session: Session,
        *,
        write: bool = False,
        allow_seller: bool = False,
    ) -> Row:
        """Revalidate current session and CSRF proof in the operation transaction."""
        actor = store.session(self._sign(b"session:" + session.token.encode()))
        if not actor:
            raise Refusal(401, "unauthenticated")
        if actor["role"] == "seller" and not allow_seller:
            raise Refusal(403, "forbidden")
        if write and not hmac.compare_digest(
            self._csrf(session).encode(), session.csrf.encode()
        ):
            raise Refusal(403, "forbidden")
        return actor

    def _csrf(self, session: Session) -> str:
        return self._sign(b"csrf:" + session.token.encode())

    def _identity(self, store: Store, session: Session) -> Row:
        actor = self.actor(store, session, allow_seller=True)
        org = actor["organization_id"]
        return {
            **actor,
            "organization": store.find("organizations", org, org),
            "csrf": self._csrf(session),
            "customers": self.settings.customers,
            "private_profiles": self.settings.customers
            and self.settings.private_profiles
            and actor["role"] == "owner",
            "private_photos": self.settings.customers
            and self.settings.private_profiles
            and self.settings.private_photos_dir is not None
            and actor["role"] == "owner",
            "reward_notices": self.settings.sales
            and self.settings.customers
            and actor["role"] == "owner",
            "reward_dispatcher": self.settings.sales
            and self.settings.customers
            and self.settings.reward_dispatcher
            and actor["role"] == "owner",
            "synthetic_assistance": self.settings.customers
            and self.settings.synthetic_assistance
            and actor["role"] in ("manager", "owner", "cashier"),
            "sales": self.settings.sales,
            "team": self.settings.sales and self.settings.team,
            "portal": bool(self.settings.portal_origin),
            "insights": bool(
                self.settings.insights and actor["role"] not in ("cashier", "seller")
            ),
        }

    def me(self, session: Session) -> Row:
        """Return only the current staff profile and organization defaults."""
        with self.store() as store:
            return self._identity(store, session)

    def authenticate(self, body: Setup | Login) -> tuple[str, Row]:
        """Provision once or verify credentials, then issue a fresh session."""
        with self._password_work():
            return self._authenticate(body)

    def _authenticate(self, body: Setup | Login) -> tuple[str, Row]:
        user = None
        if isinstance(body, Setup):
            token = self.settings.setup_token
            if not token or not hmac.compare_digest(
                body.token.get_secret_value().encode(),
                token.get_secret_value().encode(),
            ):
                raise Refusal(403, "invalid_token")
            with self.store() as store:
                if not store.empty():
                    raise Refusal(409, "conflict")
            password_hash = self._hasher.hash(body.password.get_secret_value())
        else:
            with self.store() as store:
                user = store.credentials(body.organization_id, body.username)
            try:
                self._hasher.verify(
                    user["password_hash"] if user else self._dummy,
                    body.password.get_secret_value(),
                )
            except VerificationError:
                raise Refusal(401, "invalid_credentials") from None
            if not user:
                raise Refusal(401, "invalid_credentials")
        session = Session(secrets.token_urlsafe(32))
        with self.store(write=True) as store:
            if isinstance(body, Setup):
                if not store.empty():
                    raise Refusal(409, "conflict")
                org = store.provision(body.name, body.username, password_hash)
            else:
                org = body.organization_id
            current = store.credentials(org, body.username)
            if not current or (user and current["version"] != user["version"]):
                raise Refusal(401, "invalid_credentials")
            store.start_session(
                current,
                self._sign(b"session:" + session.token.encode()),
                self.settings.session_seconds,
            )
            store.audit(
                current,
                "setup" if isinstance(body, Setup) else "login",
                current["id"],
                current["branch_id"],
            )
            return session.token, self._identity(store, session)

    def logout(self, session: Session) -> None:
        """Invalidate the current session and record the logout."""
        with self.store(write=True) as store:
            actor = self.actor(store, session, write=True, allow_seller=True)
            digest = self.session_hash(session.token)
            store.end_session(digest)
            store.conn.execute(
                "DELETE FROM customer_private_photo_grant WHERE actor_kind='owner' AND session_hash=?",
                (digest,),
            )
            store.audit(actor, "logout", actor["id"], actor["branch_id"])

    def page(self, session: Session, table: str, cursor: str | int, limit: int) -> Row:
        """Restrict resources by role before applying database scope."""
        with self.store() as store:
            actor = self.actor(store, session)
            if actor["role"] == "cashier" and table not in {
                "businesses",
                "branches",
                "registers",
            }:
                raise Refusal(403, "forbidden")
            if actor["role"] == "manager" and table == "users":
                raise Refusal(403, "forbidden")
            return store.page(table, actor, cursor, limit)

    def _authorize(
        self,
        store: Store,
        session: Session,
        table: str,
        body: Input,
        target: str | None,
    ) -> Row:
        actor = self.actor(store, session, write=True)
        owner = actor["role"] == "owner"
        if not owner and (
            actor["role"] != "admin"
            or table in {"organizations", "integration", "access", "anchor"}
        ):
            raise Refusal(403, "forbidden")
        if isinstance(body, (NewUser, EditUser)):
            if target == actor["id"] or (body.role == "admin" and not owner):
                raise Refusal(403, "forbidden")
            if target:
                previous = store.find("users", actor["organization_id"], target)
                if not previous:
                    raise Refusal(404, "not_found")
                if previous["role"] == "owner" or (
                    previous["role"] == "admin" and not owner
                ):
                    raise Refusal(403, "forbidden")
        return actor

    def command(
        self,
        session: Session,
        key: str,
        table: str,
        body: Input,
        target: str | None = None,
        *,
        covered: Callable[[], bool] | None = None,
    ) -> Row:
        """Commit a scoped change, audit event, and retry receipt together."""
        fields = body.model_dump(exclude={"password", "version"})
        if table == "users":
            fields["presale"] = int(fields["role"] == "seller")
            if fields["presale"]:
                fields["role"] = "cashier"
        password_hash = None
        password = body.password if isinstance(body, (NewUser, EditUser)) else None
        data = json.dumps(
            [
                table,
                target,
                self.source_id
                if table in {"integration", "access", "anchor"}
                else None,
                body.model_dump(mode="json"),
                password.get_secret_value() if password else None,
            ],
            sort_keys=True,
        )
        fingerprint = self._sign(b"command:" + data.encode())
        if password:
            with self.store() as store:
                self._authorize(store, session, table, body, target)
            with self._password_work():
                password_hash = self._hasher.hash(password.get_secret_value())
        with self.store(write=True) as store:
            actor = self._authorize(store, session, table, body, target)
            org = actor["organization_id"]
            receipt = store.previous(actor, key)
            if receipt:
                if receipt["fingerprint"] != fingerprint:
                    raise Refusal(409, "conflict")
                return dict(json.loads(receipt["result"]))
            if password_hash:
                fields["password_hash"] = password_hash
            result: Row
            if isinstance(body, Anchor):
                source = self.settings.mqtt
                device = store.find("installations", org, body.installation_id)
                if (
                    not self.settings.insights
                    or not source
                    or source.organization_id != org
                    or source.installation_id != body.installation_id
                    or not device
                    or not store.enabled(org, body.installation_id, self.source_id)
                ):
                    raise Refusal(403, "forbidden")
                if not store.conn.execute(
                    """SELECT 1 FROM access_revision WHERE organization_id=? AND installation_id=?
                    AND source=? AND current=1 AND enabled=1 AND calibration=0 LIMIT 1""",
                    (org, body.installation_id, self.source_id),
                ).fetchone():
                    raise Refusal(409, "conflict")
                if not covered or not covered():
                    raise Refusal(409, "conflict")
                if not reconcile(store.conn, actor, body):
                    raise Refusal(409, "stale_version")
                result = dict(
                    id=body.installation_id,
                    branch_id=device["branch_id"],
                    version=body.version + 1,
                )
                action = "occupancy." + body.reason
            elif isinstance(body, Access):
                source = self.settings.mqtt
                device = store.find("installations", org, body.installation_id)
                if (
                    not self.settings.insights
                    or not source
                    or source.organization_id != org
                    or source.installation_id != body.installation_id
                    or not device
                    or (
                        body.camera not in source.cameras
                        and (body.enabled or not body.access_id)
                    )
                ):
                    raise Refusal(403, "forbidden")
                revision = revise(store, org, device["branch_id"], self.source_id, body)
                if not revision:
                    raise Refusal(409, "stale_version")
                result = revision
                action = "access.calibrate" if body.calibration else "access.configure"
            elif isinstance(body, Integration):
                source = self.settings.mqtt
                if (
                    not source
                    or source.organization_id != org
                    or not store.find("installations", org, source.installation_id)
                ):
                    raise Refusal(404, "not_found")
                store.set_enabled(
                    org, source.installation_id, self.source_id, body.enabled
                )
                if not body.enabled:
                    store.conn.execute(
                        "UPDATE occupancy SET valid=0 WHERE organization_id=? AND installation_id=?",
                        (org, source.installation_id),
                    )
                result = {"id": source.installation_id}
                action = "integration.enable" if body.enabled else "integration.disable"
            elif target or table == "organizations":
                updated = store.update(
                    table, org, target or org, body.model_dump()["version"], fields
                )
                if updated is None:
                    if not store.find(table, org, target or org):
                        raise Refusal(404, "not_found")
                    raise Refusal(409, "stale_version")
                result = updated
                action = (
                    "organization.update"
                    if table == "organizations"
                    else f"{table}.update"
                )
            else:
                result = store.insert(table, org, fields)
                action = f"{table}.create"
            branch = result["id"] if table == "branches" else result.get("branch_id")
            store.audit(actor, action, result["id"], branch)
            store.remember(actor, key, fingerprint, json.dumps(result))
            return result
