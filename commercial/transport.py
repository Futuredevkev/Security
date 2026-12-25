"""Rules every external notice channel shares, whatever the provider."""

import ipaddress
import json
import re
import ssl
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from .models import ChannelMaturity

HEADER_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f]")
_PRIVATE_SUFFIXES = (".local", ".internal", ".lan", ".home", ".arpa")
_LOOPBACK_NAMES = {"localhost", "ip6-localhost", "ip6-loopback"}


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """A provider reply, read up to the size limit of its channel."""

    status: int
    headers: dict[str, str]
    body: bytes
    truncated: bool


def is_loopback_host(host: str) -> bool:
    """Tell whether a host name or address stays on this machine."""
    normalized = host.rstrip(".").lower()
    if normalized in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def is_trusted_https_url(url: str | None) -> bool:
    """Allow only public HTTPS origins without credentials, query, or private hosts."""
    if not url or HEADER_UNSAFE_RE.search(url) or any(ch.isspace() for ch in url):
        return False
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return False
    host = parsed.hostname.rstrip(".").lower()
    if host in _LOOPBACK_NAMES or host.endswith(_PRIVATE_SUFFIXES):
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return "." in host
    return False


def build_ssl_context(ca_file: Path | None) -> ssl.SSLContext:
    """Require TLS 1.2 or later with certificate and host verification."""
    ctx = ssl.create_default_context(
        cafile=str(ca_file) if ca_file is not None else None
    )
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def parse_retry_after(
    raw: str | None, *, minimum: int = 1, maximum: int = 3600
) -> int | None:
    """Read a Retry-After delay in seconds within the bounds of the channel."""
    cleaned = (raw or "").strip()
    if not (cleaned.isascii() and cleaned.isdigit()):
        return None
    # The length limit keeps an absurd value from reaching int()
    return max(minimum, min(maximum, int(cleaned[:9])))


def decode_json_object(raw: bytes) -> dict[str, object] | None:
    """Decode a JSON object, or nothing when the body is anything else."""
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def maturity_refusal(maturity: ChannelMaturity, host: str) -> str | None:
    """Explain why a channel may not contact a host yet, if it may not."""
    if maturity == "implemented":
        return "channel_not_tested"
    if maturity == "locally_tested" and not is_loopback_host(host):
        return "live_egress_not_certified"
    return None
