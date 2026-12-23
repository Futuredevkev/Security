"""Customer-only local authentication, invitation exchange and scoped sessions."""

import hmac
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from typing import Annotated

from argon2.exceptions import VerificationError
from pydantic import StringConstraints, model_validator

from . import portal_access as access
from .customer_inputs import Code, Profile
from .db import Database
from .models import Input, Password, Settings
from .service import Refusal, Session, password_hasher
from .store import Row

Number = Annotated[str, StringConstraints(pattern="^[A-Fa-f0-9]{16}$", to_upper=True)]


class Login(Input):
    """Use a random web number independent of the printed card and alias."""

    number: Number
    password: Password


class Register(Login):
    """Enroll with a branch invitation or replace web access after an identity check."""

    code: Code
    consent: bool
    profile: Profile | None = None
    visits: bool | None = None

    @model_validator(mode="after")
    def affirmative(self) -> "Register":
        """Require independent registration and visit decisions on new profiles."""
        if not self.consent or (self.profile is None) != (self.visits is None):
            raise ValueError("Invalid registration decision")
        return self


@dataclass(frozen=True)
class Subject:
    """Only a validated cookie can establish a customer scope."""

    org: str
    branch: str
    customer: str
    number: str
    expires: int


class Auth:
    """Allow one session per enrollment and bound password cost independently of staff."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = Database(settings.database)
        self.secret = settings.secret.get_secret_value().encode()
        self.ttl = min(settings.session_seconds, 1800)
        self.limit = settings.auth_per_minute
        self._hasher = password_hasher()
        self._dummy = self._hasher.hash(secrets.token_urlsafe())
        self._workers = threading.BoundedSemaphore(2)
        self._lock = threading.Lock()
        self._attempts: deque[float] = deque()

    def csrf(self, token: str) -> str:
        """Bind a proof to the browser session using a portal-specific domain."""
        return hmac.digest(
            self.secret, b"portal-csrf:" + token.encode(), "sha256"
        ).hex()

    def _session(self, token: str) -> str:
        return hmac.digest(
            self.secret, b"portal-session:" + token.encode(), "sha256"
        ).hex()

    def session_hash(self, token: str) -> str:
        """Return the storage digest for a customer portal session token."""
        return self._session(token)

    def subject(
        self, conn: sqlite3.Connection, session: Session, *, write: bool = True
    ) -> Subject:
        """Recheck active registration, expiry and CSRF under the operation lock."""
        row = conn.execute(
            """SELECT c.organization_id,c.branch_id,c.id,a.number,a.expires
            FROM portal_account a JOIN customer c ON c.id=a.customer_id
            WHERE a.session=? AND a.issued<=unixepoch() AND a.expires>unixepoch()
            AND c.active AND NOT EXISTS(SELECT 1 FROM portal_request WHERE customer_id=c.id)""",
            (self._session(session.token),),
        ).fetchone()
        if not row:
            raise Refusal(401, "unauthenticated")
        if write and not hmac.compare_digest(
            self.csrf(session.token).encode(), session.csrf.encode()
        ):
            raise Refusal(403, "forbidden")
        return Subject(*row)

    def _password(
        self, password: Password, expected: str | None, *, create: bool = False
    ) -> str:
        with self._lock:
            now = time.monotonic()
            while self._attempts and self._attempts[0] <= now - 60:
                self._attempts.popleft()
            if len(self._attempts) >= self.limit or not self._workers.acquire(
                blocking=False
            ):
                raise Refusal(429, "rate_limited")
            self._attempts.append(now)
        try:
            if create:
                return self._hasher.hash(password.get_secret_value())
            self._hasher.verify(expected or self._dummy, password.get_secret_value())
            if not expected:
                raise Refusal(401, "invalid_credentials")
            return expected
        except VerificationError:
            raise Refusal(401, "invalid_credentials") from None
        finally:
            self._workers.release()

    def recheck(self, session: Session, password: Password) -> None:
        """Check a fresh password before granting spend or closure permission."""
        with self.db.transaction() as conn:
            subject = self.subject(conn, session)
            expected = conn.execute(
                "SELECT password_hash FROM portal_account WHERE customer_id=?",
                (subject.customer,),
            ).fetchone()[0]
        self._password(password, expected)

    def _register(
        self, conn: sqlite3.Connection, body: Register, password_hash: str
    ) -> str:
        purpose = "invite" if body.profile else "activate"
        invitation = conn.execute(
            """DELETE FROM portal_code WHERE digest=? AND purpose=?
            AND created<=unixepoch() AND expires>unixepoch()
            RETURNING organization_id,branch_id,customer_id""",
            (access.digest(body.code), purpose),
        ).fetchone()
        if not invitation:
            raise Refusal(401, "invalid_credentials")
        org, branch, target = invitation
        if body.profile:
            target = secrets.token_hex(16)
            profile = body.profile
            conn.execute(
                """INSERT INTO customer
                (organization_id,branch_id,id,name,sort_key,language,created,visits)
                VALUES(?,?,?,?,?,?,unixepoch(),?)""",
                (
                    org,
                    branch,
                    target,
                    profile.name,
                    unicodedata.normalize("NFC", profile.name).casefold(),
                    profile.language,
                    body.visits,
                ),
            )
            access.log(conn, target, "registry", "registry-v1", True)
            access.log(conn, target, "consent", "visits-v1", body.visits)
        conn.execute(
            """INSERT INTO portal_account(customer_id,number,password_hash,issued,expires)
            VALUES(?,?,?,0,0)""",
            (target, body.number, password_hash),
        )
        access.log(conn, target, "register", "portal-v1", True)
        return str(target)

    def authenticate(self, body: Login) -> tuple[str, Row]:
        """Perform expensive password work outside the lock, then check for races."""
        if isinstance(body, Register):
            password_hash = self._password(body.password, None, create=True)
        else:
            with self.db.transaction() as conn:
                row = conn.execute(
                    "SELECT password_hash FROM portal_account WHERE number=?",
                    (body.number,),
                ).fetchone()
            password_hash = self._password(body.password, row[0] if row else None)
        token = secrets.token_urlsafe(32)
        with self.db.transaction(write=True) as conn:
            if isinstance(body, Register):
                self._register(conn, body, password_hash)
            row = conn.execute(
                """UPDATE portal_account SET session=?,issued=unixepoch(),expires=unixepoch()+?
                WHERE number=? AND password_hash=? RETURNING customer_id""",
                (self._session(token), self.ttl, body.number, password_hash),
            ).fetchone()
            if not row:
                raise Refusal(401, "invalid_credentials")
            self.subject(conn, Session(token), write=False)
            clear_session_codes(conn, row[0])
            conn.execute(
                "DELETE FROM customer_private_photo_grant WHERE customer_id=? AND actor_kind='titular'",
                (row[0],),
            )
            conn.execute(
                "DELETE FROM customer_contact_challenge WHERE customer_id=? AND status='pending'",
                (row[0],),
            )
            access.log(conn, row[0], "login")
        return token, dict(csrf=self.csrf(token))


def clear_session_codes(conn: sqlite3.Connection, customer: str) -> None:
    """Revoke only the proofs associated with the web session."""
    conn.execute(
        "DELETE FROM portal_code WHERE customer_id=? AND purpose IN ('authorize','present')",
        (customer,),
    )
