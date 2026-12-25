"""Bound password work without letting anonymous traffic lock out known people.

Neither service trusts forwarded client addresses, and the portal always sits
behind a gateway, so an address cannot tell visitors apart. A signed device
cookie does instead. It only picks the lane that checks the password. It never
replaces the password, and it carries no name, number or account identifier.
"""

import hmac
import secrets
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager

from . import Refusal

DEVICE_SECONDS = 180 * 86400
_ACCOUNT_PER_MINUTE = 10
_REMEMBERED = 8
_COOKIE_LIMIT = 1024
_KNOWN_WAIT_SECONDS = 3.0


class PasswordGate:
    """Keep separate password budgets for anonymous and known callers."""

    def __init__(self, secret: bytes, domain: str, per_minute: int):
        self._secret = secret
        self._domain = domain
        self._per_minute = per_minute
        self._lock = threading.Lock()
        self._anonymous = threading.BoundedSemaphore(2)
        self._known = threading.BoundedSemaphore(1)
        self._windows: dict[str, deque[float]] = {}

    def _sign(self, account: str, issued: str, nonce: str) -> str:
        data = f"{self._domain}:{issued}:{nonce}:{account}".encode()
        return hmac.digest(self._secret, data, "sha256").hex()

    def _entry(self, account: str, cookie: str) -> str | None:
        """Return the unexpired entry signed for this account, if any."""
        if len(cookie) > _COOKIE_LIMIT:
            return None
        now = int(time.time())
        for entry in cookie.split("~")[:_REMEMBERED]:
            parts = entry.split(".")
            if len(parts) != 3 or not parts[0].isdecimal() or not entry.isascii():
                continue
            issued, nonce, signature = parts
            if not 0 <= now - int(issued) < DEVICE_SECONDS:
                continue
            if hmac.compare_digest(self._sign(account, issued, nonce), signature):
                return entry
        return None

    def remember(self, account: str, cookie: str) -> str:
        """Add an account that just proved its password to the device cookie."""
        kept = [
            entry
            for entry in (cookie.split("~") if len(cookie) <= _COOKIE_LIMIT else [])
            if entry and entry != self._entry(account, entry)
        ]
        issued, nonce = str(int(time.time())), secrets.token_urlsafe(12)
        fresh = f"{issued}.{nonce}.{self._sign(account, issued, nonce)}"
        return "~".join([fresh, *kept[: _REMEMBERED - 1]])

    def _admit(self, budgets: dict[str, int]) -> None:
        """Count one attempt against every budget, or against none of them."""
        now = time.monotonic()
        with self._lock:
            for key in [k for k, v in self._windows.items() if v[-1] <= now - 60]:
                del self._windows[key]
            for key, limit in budgets.items():
                window = self._windows.get(key, deque())
                while window and window[0] <= now - 60:
                    window.popleft()
                if len(window) >= limit:
                    raise Refusal(429, "rate_limited")
            for key in budgets:
                self._windows.setdefault(key, deque()).append(now)

    @contextmanager
    def login(self, account: str, cookie: str = "") -> Iterator[None]:
        """Admit one sign-in, keeping known devices apart from anonymous traffic."""
        per_account = min(_ACCOUNT_PER_MINUTE, self._per_minute)
        if self._entry(account, cookie):
            with self._known_work(f"device:{account}", per_account):
                yield
            return
        if not self._anonymous.acquire(blocking=False):
            raise Refusal(429, "rate_limited")
        try:
            self._admit(
                {"anonymous": self._per_minute, f"account:{account}": per_account}
            )
            yield
        finally:
            self._anonymous.release()

    @contextmanager
    def session(self, subject: str) -> Iterator[None]:
        """Admit password work requested through an already valid session."""
        with self._known_work(f"session:{subject}", self._per_minute):
            yield

    @contextmanager
    def _known_work(self, key: str, limit: int) -> Iterator[None]:
        self._admit({key: limit})
        if not self._known.acquire(timeout=_KNOWN_WAIT_SECONDS):
            raise Refusal(429, "rate_limited")
        try:
            yield
        finally:
            self._known.release()
