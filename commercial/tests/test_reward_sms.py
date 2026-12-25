"""Contract, TLS, segment, opt-out, reconciliation, and E2E tests for the SMS adapter."""

from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import http.server
import io
import ipaddress
import json
import logging
import re
import secrets
import ssl
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from commercial import (
    admin,
    callbacks,
    contact_preferences,
    portal,
    reward_notices,
    reward_sms,
)
from commercial.campaign_rules import Rules
from commercial.contact_preferences import ExternalChannel, VerificationDelivery
from commercial.models import (
    PrivateKeyring,
    Settings,
    SmsCredentials,
    SmsSettings,
)
from commercial.reward_notices import DispatchMessage, NoticeTransport, TransportResult
from commercial.reward_sms import (
    SmsNoticeTransport,
    SmsSegmentLimitError,
    analyze_sms_segments,
    apply_verified_sms_opt_out_in_tx,
    apply_verified_sms_status_callback_in_tx,
    poll_accepted_sms_dispatches,
    render_reward_sms,
    render_verification_sms,
    transliterate_gsm7_safe,
    validate_sms_config,
    verify_generic_sms_signature,
    verify_twilio_signature,
    write_sms_credentials_file,
)
from commercial.service import Refusal, Service
from commercial.store import Row
from commercial.tests.test_api import ORIGIN, PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition
from commercial.tests.test_portal import PORTAL, PortalFixture
from commercial.tests.test_reward_notices import FakeTransport

HOOKS = "https://hooks.example.test"
SENTINEL_PHONE = "+59899445566"
SENTINEL_EMAIL = "winner.sms.fallback@example.test"
SENTINEL_AUTH_SECRET = "TwilioAuthToken-SuperSecret-998877!"
SENTINEL_WEBHOOK_SECRET = "SmsWebhookSecret-Isolated-665544!"
TWILIO_ACCOUNT_SID = "AC" + "a" * 32
TWILIO_SERVICE_SID = "MG" + "b" * 32
TWILIO_FROM_NUMBER = "+14155550100"


def _make_keyring(key_id: str = "k1") -> PrivateKeyring:
    raw = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    return PrivateKeyring.model_validate(
        {"active_key_id": key_id, "keys": {key_id: raw}}
    )


def _generate_loopback_pki(directory: Path) -> tuple[Path, Path, Path, Path]:
    """Generate an ephemeral CA, loopback server cert, server key, and untrusted CA."""
    now_dt = datetime.datetime.now(datetime.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic SMS CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now_dt - datetime.timedelta(minutes=5))
        .not_valid_after(now_dt + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )

    srv_key = ec.generate_private_key(ec.SECP256R1())
    srv_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    srv_cert = (
        x509.CertificateBuilder()
        .subject_name(srv_name)
        .issuer_name(ca_name)
        .public_key(srv_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now_dt - datetime.timedelta(minutes=5))
        .not_valid_after(now_dt + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    wrong_key = ec.generate_private_key(ec.SECP256R1())
    wrong_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Wrong SMS CA")])
    wrong_cert = (
        x509.CertificateBuilder()
        .subject_name(wrong_name)
        .issuer_name(wrong_name)
        .public_key(wrong_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now_dt - datetime.timedelta(minutes=5))
        .not_valid_after(now_dt + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(wrong_key, hashes.SHA256())
    )

    ca_path = directory / "ca.pem"
    cert_path = directory / "server.pem"
    key_path = directory / "server.key"
    wrong_ca_path = directory / "wrong_ca.pem"
    ca_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    cert_path.write_bytes(srv_cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        srv_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    wrong_ca_path.write_bytes(wrong_cert.public_bytes(serialization.Encoding.PEM))
    return ca_path, cert_path, key_path, wrong_ca_path


def _sign_twilio(url: str, params: dict[str, str], secret: str) -> str:
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.digest(secret.encode("utf-8"), data.encode("utf-8"), hashlib.sha1)
    return base64.b64encode(digest).decode("ascii")


def _sign_generic(timestamp: int, body: bytes, secret: str) -> str:
    payload = f"{timestamp}.".encode("ascii") + body
    return (
        "sha256=" + hmac.digest(secret.encode("utf-8"), payload, hashlib.sha256).hex()
    )


@dataclass
class RecordedHttpRequest:
    """Captured request details on the local TLS SMS test gateway."""

    method: str
    path: str
    headers: dict[str, str]
    body: bytes


@dataclass
class ScriptedHttpAction:
    """Next scripted behavior for the local HTTPS SMS gateway."""

    status: int = 201
    json_body: dict[str, Any] | None = None
    raw_body: bytes | None = None
    headers: dict[str, str] | None = None
    drop_after_read: bool = False
    delay_seconds: float = 0.0


class LocalHttpsSmsServer:
    """Real stdlib TLS 1.2+ loopback HTTPS server implementing Twilio & Generic contracts."""

    def __init__(self, cert_file: Path, key_file: Path) -> None:
        self.expected_auth: str | None = None
        self.requests: list[RecordedHttpRequest] = []
        self.scripted_post: list[ScriptedHttpAction] = []
        self.twilio_messages: dict[str, dict[str, Any]] = {}
        self.generic_messages: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._stopped = False
        self._server = self._build_server(cert_file, key_file)
        self.port = int(self._server.server_address[1])
        self.base_url = f"https://127.0.0.1:{self.port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )

    def _build_server(
        self, cert_file: Path, key_file: Path
    ) -> http.server.ThreadingHTTPServer:
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return

            def _record_and_check_auth(self, body: bytes) -> bool:
                lower = {k.lower(): v for k, v in self.headers.items()}
                with parent._lock:
                    parent.requests.append(
                        RecordedHttpRequest(
                            method=self.command,
                            path=self.path,
                            headers=lower,
                            body=body,
                        )
                    )
                    expected = parent.expected_auth
                if expected is not None and lower.get("authorization") != expected:
                    self._send_json(401, {"code": 20003, "message": "Authenticate"})
                    return False
                return True

            def _send_json(
                self,
                status: int,
                payload: dict[str, Any],
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                encoded = json.dumps(payload).encode("utf-8")
                self._send_raw(
                    status,
                    encoded,
                    content_type="application/json",
                    extra_headers=extra_headers,
                )

            def _send_raw(
                self,
                status: int,
                raw: bytes,
                *,
                content_type: str = "application/json",
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Connection", "close")
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length) if length > 0 else b""
                if not self._record_and_check_auth(body):
                    return
                action: ScriptedHttpAction | None = None
                with parent._lock:
                    if parent.scripted_post:
                        action = parent.scripted_post.pop(0)
                if action is not None:
                    if action.delay_seconds > 0:
                        time.sleep(action.delay_seconds)
                    if action.drop_after_read:
                        self.close_connection = True
                        return
                    if action.raw_body is not None:
                        self._send_raw(
                            action.status, action.raw_body, extra_headers=action.headers
                        )
                        return
                    self._send_json(
                        action.status,
                        action.json_body or {},
                        extra_headers=action.headers,
                    )
                    return

                parsed = urlparse(self.path)
                if parsed.path.endswith("/Messages.json"):
                    form = {
                        k: v[0]
                        for k, v in parse_qs(
                            body.decode("utf-8"), keep_blank_values=True
                        ).items()
                    }
                    sid = "SM" + secrets.token_hex(16)
                    record: dict[str, Any] = {
                        "sid": sid,
                        "account_sid": TWILIO_ACCOUNT_SID,
                        "status": "queued",
                        "to": form.get("To", ""),
                        "from": form.get("From", ""),
                        "messaging_service_sid": form.get("MessagingServiceSid"),
                        "body": form.get("Body", ""),
                        "error_code": None,
                        "num_segments": str(
                            analyze_sms_segments(form.get("Body", "")).segments
                        ),
                    }
                    with parent._lock:
                        parent.twilio_messages[sid] = record
                    self._send_json(201, record)
                    return

                if parsed.path == "/v1/sms/send":
                    data = json.loads(body.decode("utf-8"))
                    ref = str(data.get("client_ref") or f"gw-{secrets.token_hex(8)}")
                    idem = str(data.get("idempotency_key") or "")
                    record = {
                        "provider_ref": ref,
                        "idempotency_key": idem,
                        "status": "accepted",
                        "to": data.get("to"),
                        "body": data.get("body"),
                        "encoding": data.get("encoding"),
                        "segments": data.get("segments"),
                    }
                    with parent._lock:
                        parent.generic_messages[idem] = record
                        parent.generic_messages[ref] = record
                    self._send_json(202, record)
                    return

                self._send_json(404, {"error_code": "not_found"})

            def do_GET(self) -> None:
                if not self._record_and_check_auth(b""):
                    return
                parsed = urlparse(self.path)
                match = re.fullmatch(
                    r"/2010-04-01/Accounts/(AC[0-9a-fA-F]{32})/Messages/((?:SM|MM)[0-9a-fA-F]{32})\.json",
                    parsed.path,
                )
                if match:
                    acct, sid = match.group(1), match.group(2)
                    with parent._lock:
                        rec = parent.twilio_messages.get(sid)
                    if rec is None or rec.get("account_sid") != acct:
                        self._send_json(404, {"code": 20404, "message": "Not found"})
                        return
                    self._send_json(200, rec)
                    return

                if parsed.path == "/v1/sms/status":
                    qs = parse_qs(parsed.query)
                    idem = qs.get("idempotency_key", [""])[0]
                    ref = qs.get("provider_ref", [""])[0]
                    with parent._lock:
                        rec = parent.generic_messages.get(
                            idem
                        ) or parent.generic_messages.get(ref)
                    if rec is None:
                        self._send_json(404, {"status": "unknown"})
                        return
                    self._send_json(200, rec)
                    return

                self._send_json(404, {"error_code": "not_found"})

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        return server

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(2)


def _sample_dispatch_message(
    *,
    destination: str = SENTINEL_PHONE,
    language: str = "es-UY",
    rehearsal: bool = False,
    channel: Any = "sms",
    portal_url: str | None = None,
    organization_name: str = "Cafe Sol",
    body_text: str | None = None,
) -> DispatchMessage:
    subject, default_body = reward_notices._render_neutral_message(
        language=language,
        organization_name=organization_name,
        portal_url=portal_url,
    )
    return DispatchMessage(
        dispatch_id=secrets.token_hex(16),
        notice_id=secrets.token_hex(16),
        installation_id=secrets.token_hex(16),
        organization_id=secrets.token_hex(16),
        branch_id=secrets.token_hex(16),
        purpose="award_available",
        channel=channel,
        idempotency_key=f"idem-{secrets.token_hex(16)}",
        destination=destination,
        destination_version=1,
        language=language,
        organization_name=organization_name,
        branch_name="Centro",
        rehearsal=rehearsal,
        subject=subject,
        body_text=body_text if body_text is not None else default_body,
        portal_url=portal_url,
    )


class TestSmsConfigAndSegments(unittest.TestCase):
    """Validate SMS configuration boundaries, CLI helpers, and GSM-7/UCS-2 counting."""

    def test_settings_validation_and_secret_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "store.db"
            keyring_path = root / "keyring.json"
            photos_dir = root / "photos"
            creds_path = root / "sms-creds.json"
            web_creds_path = (
                Path(reward_sms.__file__).resolve().parent / "web" / "creds.json"
            )
            write_sms_credentials_file(
                creds_path,
                SENTINEL_AUTH_SECRET,
                webhook_secret=SENTINEL_WEBHOOK_SECRET,
                credential_id="c1",
            )

            # Valid Twilio settings with +598 sender, US E.164, and alphanumeric sender.
            for sender in ("+59899112233", "+14155550100", "MiTienda"):
                sms_ok = SmsSettings(
                    provider="twilio_v2010",
                    base_url="https://127.0.0.1:8443",
                    account_sid=TWILIO_ACCOUNT_SID,
                    from_number=sender,
                    credentials_file=creds_path,
                )
                self.assertEqual(sms_ok.from_number, sender)

            # Valid MessagingServiceSid without from_number.
            sms_ms = SmsSettings(
                provider="twilio_v2010",
                base_url="https://127.0.0.1:8443",
                account_sid=TWILIO_ACCOUNT_SID,
                messaging_service_sid=TWILIO_SERVICE_SID,
                credentials_file=creds_path,
            )
            self.assertEqual(sms_ms.messaging_service_sid, TWILIO_SERVICE_SID)

            # Plaintext HTTP, embedded path, userinfo, and localhost callback rejected.
            for bad_url in (
                "http://127.0.0.1:8443",
                "https://user:pass@127.0.0.1:8443",
                "https://127.0.0.1:8443/path",
                "https://127.0.0.1:8443?x=1",
            ):
                with self.assertRaises(ValidationError):
                    SmsSettings(
                        provider="twilio_v2010",
                        base_url=bad_url,
                        account_sid=TWILIO_ACCOUNT_SID,
                        from_number=TWILIO_FROM_NUMBER,
                        credentials_file=creds_path,
                    )

            for bad_cb in (
                "http://hooks.example.com/sms",
                "https://localhost/sms",
                "https://127.0.0.1/sms",
                "https://192.168.1.10/sms",
                "https://gateway.local/sms",
                "https://hooks.example.com/sms?token=abc",
            ):
                with self.assertRaises(ValidationError):
                    SmsSettings(
                        provider="twilio_v2010",
                        base_url="https://127.0.0.1:8443",
                        account_sid=TWILIO_ACCOUNT_SID,
                        from_number=TWILIO_FROM_NUMBER,
                        credentials_file=creds_path,
                        status_callback_url=bad_cb,
                    )

            # Mutual exclusions and provider-specific requirements.
            with self.assertRaises(ValidationError):
                SmsSettings(
                    provider="twilio_v2010",
                    base_url="https://127.0.0.1:8443",
                    account_sid=TWILIO_ACCOUNT_SID,
                    from_number=TWILIO_FROM_NUMBER,
                    messaging_service_sid=TWILIO_SERVICE_SID,
                    credentials_file=creds_path,
                )
            with self.assertRaises(ValidationError):
                SmsSettings(
                    provider="generic_https",
                    base_url="https://127.0.0.1:8443",
                    credentials_file=creds_path,
                )
            with self.assertRaises(ValidationError):
                SmsSettings(
                    provider="generic_https",
                    base_url="https://127.0.0.1:8443",
                    send_path="/v1/../evil",
                    credentials_file=creds_path,
                )

            # Secret isolation boundaries in Settings.
            session_secret = "z" * 48
            session_secret_val = SecretStr(session_secret)
            with self.assertRaises(ValidationError):
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=session_secret_val,
                    sms=SmsSettings(
                        provider="twilio_v2010",
                        base_url="https://127.0.0.1:8443",
                        account_sid=TWILIO_ACCOUNT_SID,
                        from_number=TWILIO_FROM_NUMBER,
                        credentials_file=db_path,
                    ),
                )
            with self.assertRaises(ValidationError):
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=session_secret_val,
                    customers=True,
                    private_keyring_file=keyring_path,
                    sms=SmsSettings(
                        provider="twilio_v2010",
                        base_url="https://127.0.0.1:8443",
                        account_sid=TWILIO_ACCOUNT_SID,
                        from_number=TWILIO_FROM_NUMBER,
                        credentials_file=keyring_path,
                    ),
                )
            with self.assertRaises(ValidationError):
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=session_secret_val,
                    customers=True,
                    private_photos_dir=photos_dir,
                    sms=SmsSettings(
                        provider="twilio_v2010",
                        base_url="https://127.0.0.1:8443",
                        account_sid=TWILIO_ACCOUNT_SID,
                        from_number=TWILIO_FROM_NUMBER,
                        credentials_file=photos_dir / "creds.json",
                    ),
                )
            with self.assertRaises(ValidationError):
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=session_secret_val,
                    sms=SmsSettings(
                        provider="twilio_v2010",
                        base_url="https://127.0.0.1:8443",
                        account_sid=TWILIO_ACCOUNT_SID,
                        from_number=TWILIO_FROM_NUMBER,
                        credentials_file=web_creds_path,
                    ),
                )
            with self.assertRaises(ValidationError):
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=session_secret_val,
                    sms=SmsSettings(
                        provider="twilio_v2010",
                        base_url="https://127.0.0.1:8443",
                        account_sid=TWILIO_ACCOUNT_SID,
                        from_number=TWILIO_FROM_NUMBER,
                        credentials_file=creds_path,
                        ca_file=creds_path,
                    ),
                )
            with self.assertRaises(ValidationError):
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=session_secret_val,
                    sms=SmsSettings(
                        provider="twilio_v2010",
                        base_url="https://127.0.0.1:8443",
                        account_sid=TWILIO_ACCOUNT_SID,
                        from_number=TWILIO_FROM_NUMBER,
                        credentials=SmsCredentials.model_validate(
                            {"credential_id": "c1", "auth_secret": session_secret}
                        ),
                    ),
                )
        # Validate empty deployment example files exist and contain zero secrets.
        deploy_dir = Path(reward_sms.__file__).resolve().parent / "deployment"
        sms_ex = json.loads(
            (deploy_dir / "sms.example.json").read_text(encoding="utf-8")
        )
        creds_ex = json.loads(
            (deploy_dir / "sms-credentials.example.json").read_text(encoding="utf-8")
        )
        self.assertEqual(sms_ex["sms"]["base_url"], "")
        self.assertEqual(sms_ex["sms"]["account_sid"], "")
        self.assertEqual(sms_ex["sms"]["from_number"], "")
        self.assertEqual(sms_ex["sms"]["credentials_file"], "")
        self.assertEqual(sms_ex["sms"]["maturity"], "locally_tested")
        self.assertEqual(creds_ex["auth_secret"], "")
        self.assertIsNone(creds_ex["webhook_secret"])

    def test_admin_cli_set_and_check_sms_config_without_secret_leak(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ca_path, _, _, _ = _generate_loopback_pki(root)
            creds_path = root / "sms-creds.json"
            cfg_path = root / "settings.json"
            db_path = root / "store.db"

            prompts = iter(
                [
                    SENTINEL_AUTH_SECRET,
                    SENTINEL_AUTH_SECRET,
                    SENTINEL_WEBHOOK_SECRET,
                    SENTINEL_WEBHOOK_SECRET,
                ]
            )
            stdout_set = io.StringIO()
            with (
                patch(
                    "commercial.admin.getpass.getpass",
                    side_effect=lambda _: next(prompts),
                ),
                patch("sys.stdout", stdout_set),
                patch(
                    "sys.argv",
                    [
                        "admin",
                        "set-sms-credentials",
                        str(creds_path),
                        "--auth-username",
                        "SK" + "1" * 32,
                        "--credential-id",
                        "c2",
                        "--with-webhook-secret",
                    ],
                ),
            ):
                admin.main()
            self.assertIn("credential_id c2", stdout_set.getvalue())
            self.assertNotIn(SENTINEL_AUTH_SECRET, stdout_set.getvalue())
            self.assertNotIn(SENTINEL_WEBHOOK_SECRET, stdout_set.getvalue())

            cfg_json = json.dumps(
                {
                    "database": str(db_path),
                    "origin": ORIGIN,
                    "secret": "s" * 48,
                    "sms": {
                        "provider": "twilio_v2010",
                        "provider_name": "sms",
                        "maturity": "locally_tested",
                        "base_url": "https://127.0.0.1:8443",
                        "ca_file": str(ca_path),
                        "account_sid": TWILIO_ACCOUNT_SID,
                        "from_number": TWILIO_FROM_NUMBER,
                        "credentials_file": str(creds_path),
                        "max_segments": 2,
                        "estimated_segment_cost_minor": 4,
                        "cost_currency": "USD",
                    },
                }
            )
            cfg_path.write_text(cfg_json, encoding="utf-8")

            stdout_check = io.StringIO()
            with (
                patch("sys.stdout", stdout_check),
                patch("sys.argv", ["admin", "check-sms-config", str(cfg_path)]),
            ):
                admin.main()
            out = stdout_check.getvalue()
            self.assertNotIn(SENTINEL_AUTH_SECRET, out)
            self.assertNotIn(SENTINEL_WEBHOOK_SECRET, out)
            parsed = json.loads(out)
            self.assertEqual(parsed["provider"], "twilio_v2010")
            self.assertEqual(parsed["credential_id"], "c2")
            self.assertTrue(parsed["webhook_secret_configured"])
            self.assertTrue(parsed["loopback_only"])
            self.assertTrue(parsed["outbound_reconcile_supported"])
            self.assertEqual(parsed["max_segments"], 2)

            summary = validate_sms_config(Settings.model_validate_json(cfg_json))
            self.assertEqual(summary["sender_mode"], "e164")

    def test_gsm7_ucs2_segment_boundaries_and_cost_limits(self) -> None:
        # Exact GSM-7 160 vs 161 septet boundary.
        a160 = analyze_sms_segments("A" * 160, estimated_segment_cost_minor=5)
        self.assertEqual(
            (a160.encoding, a160.units, a160.segments, a160.estimated_cost_minor),
            ("gsm7", 160, 1, 5),
        )

        a161 = analyze_sms_segments("A" * 161, estimated_segment_cost_minor=5)
        self.assertEqual(
            (a161.encoding, a161.units, a161.segments, a161.estimated_cost_minor),
            ("gsm7", 161, 2, 10),
        )

        # GSM-7 extension char (€ = 2 septets) cannot split across 153-septet boundary.
        boundary_ext = "A" * 152 + "€" + "B" * 151 + "C"
        ext_res = analyze_sms_segments(boundary_ext)
        self.assertEqual(ext_res.encoding, "gsm7")
        self.assertEqual(ext_res.units, 306)
        self.assertEqual(ext_res.segments, 3)

        # Rioplatense Spanish neutral text has 'á' (non-GSM-7) -> UCS-2 (70/67 -> 2 segments).
        es_msg = "Tenés una novedad de Cafe Sol. Consultá tu portal habitual o acercate al local."
        es_raw = analyze_sms_segments(es_msg)
        self.assertEqual(es_raw.encoding, "ucs2")
        self.assertEqual(es_raw.segments, 2)
        self.assertEqual(es_raw.non_gsm7_count, 1)

        # Opt-in GSM-7 transliteration converts 'á'->'a' while preserving GSM-7 'é' -> 1 segment.
        es_opt = transliterate_gsm7_safe(es_msg)
        self.assertIn("Tenés", es_opt)
        self.assertIn("Consulta", es_opt)
        es_opt_res = analyze_sms_segments(es_opt)
        self.assertEqual(es_opt_res.encoding, "gsm7")
        self.assertEqual(es_opt_res.segments, 1)

        # Surrogate pair (emoji = 2 UTF-16 code units) never splits across 67-unit boundary.
        surrogate_text = "x" * 66 + "\U0001f381" + "y" * 65 + "z"
        surr_res = analyze_sms_segments(surrogate_text)
        self.assertEqual(surr_res.encoding, "ucs2")
        self.assertEqual(surr_res.units, 66 + 2 + 65 + 1)
        self.assertEqual(surr_res.segments, 3)

        # Rendering enforces max_segments and strips untrusted localhost URLs.
        sms_one_seg = SmsSettings(
            provider="twilio_v2010",
            base_url="https://127.0.0.1:8443",
            account_sid=TWILIO_ACCOUNT_SID,
            from_number=TWILIO_FROM_NUMBER,
            credentials=SmsCredentials.model_validate(
                {"credential_id": "c1", "auth_secret": SENTINEL_AUTH_SECRET}
            ),
            max_segments=1,
            gsm7_cost_optimize=False,
        )
        with self.assertRaises(SmsSegmentLimitError):
            render_reward_sms(_sample_dispatch_message(language="es-UY"), sms_one_seg)

        sms_one_seg_opt = sms_one_seg.model_copy(update={"gsm7_cost_optimize": True})
        body_opt, info_opt = render_reward_sms(
            _sample_dispatch_message(
                language="es-UY", portal_url="https://localhost:8766"
            ),
            sms_one_seg_opt,
        )
        self.assertEqual(info_opt.encoding, "gsm7")
        self.assertEqual(info_opt.segments, 1)
        self.assertNotIn("localhost", body_opt)

        # Verification SMS contains 6-digit OTP and zero URLs.
        otp_body, otp_info = render_verification_sms(
            VerificationDelivery(
                challenge_id="1" * 32,
                organization_id="2" * 32,
                branch_id="3" * 32,
                destination_type="phone",
                delivery_channel="sms",
                destination="+5491155551234",
                code="482910",
                language="en",
                expires_ts=int(time.time()) + 900,
            ),
            sms_one_seg,
        )
        self.assertIn("482910", otp_body)
        self.assertNotIn("http", otp_body.lower())
        self.assertEqual(otp_info.encoding, "gsm7")
        self.assertEqual(otp_info.segments, 1)


class TestSmsTransportContracts(unittest.TestCase):
    """Test real HTTPS TLS loopback transport for Twilio v2010 and Generic HTTPS."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ca_path, cert_path, key_path, self.wrong_ca_path = _generate_loopback_pki(
            self.root
        )
        self.server = LocalHttpsSmsServer(cert_path, key_path)
        self.server.start()
        self.creds_path = self.root / "sms-creds.json"
        write_sms_credentials_file(
            self.creds_path,
            SENTINEL_AUTH_SECRET,
            webhook_secret=SENTINEL_WEBHOOK_SECRET,
            credential_id="c1",
        )

    def tearDown(self) -> None:
        self.server.stop()
        self._tmp.cleanup()

    def _twilio_settings(self, **overrides: Any) -> SmsSettings:
        params: dict[str, Any] = {
            "provider": "twilio_v2010",
            "provider_name": "sms",
            "maturity": "locally_tested",
            "base_url": self.server.base_url,
            "ca_file": self.ca_path,
            "account_sid": TWILIO_ACCOUNT_SID,
            "from_number": TWILIO_FROM_NUMBER,
            "credentials_file": self.creds_path,
            "timeout_seconds": 3,
            "max_segments": 2,
        }
        params.update(overrides)
        return SmsSettings(**params)

    def _generic_settings(self, **overrides: Any) -> SmsSettings:
        params: dict[str, Any] = {
            "provider": "generic_https",
            "provider_name": "sms",
            "maturity": "locally_tested",
            "base_url": self.server.base_url,
            "ca_file": self.ca_path,
            "from_number": "+59890000000",
            "send_path": "/v1/sms/send",
            "status_path": "/v1/sms/status",
            "credentials_file": self.creds_path,
            "timeout_seconds": 3,
            "max_segments": 2,
        }
        params.update(overrides)
        return SmsSettings(**params)

    def test_tls_verification_maturity_rehearsal_and_no_redirects(self) -> None:
        # 1. Untrusted CA fails closed before transmitting auth credentials.
        bad_ca_transport = SmsNoticeTransport(
            self._twilio_settings(ca_file=self.wrong_ca_path)
        )
        res_tls = bad_ca_transport.send(_sample_dispatch_message())
        self.assertEqual(res_tls.outcome, "transient_failed")
        self.assertEqual(res_tls.reason, "sms_tls_verification_failed")
        self.assertEqual(len(self.server.requests), 0)

        # 2. Maturity gates: implemented blocks all; locally_tested blocks external hosts.
        impl_transport = SmsNoticeTransport(
            self._twilio_settings(maturity="implemented")
        )
        res_impl = impl_transport.send(_sample_dispatch_message())
        self.assertEqual(res_impl.outcome, "permanent_rejected")
        self.assertEqual(res_impl.reason, "channel_not_tested")

        ext_transport = SmsNoticeTransport(
            self._twilio_settings(
                base_url="https://api.twilio.com", maturity="locally_tested"
            )
        )
        res_ext = ext_transport.send(_sample_dispatch_message())
        self.assertEqual(res_ext.outcome, "permanent_rejected")
        self.assertEqual(res_ext.reason, "live_egress_not_certified")

        # 3. Rehearsal guard refuses rehearsal messages.
        transport = SmsNoticeTransport(self._twilio_settings())
        res_reh = transport.send(_sample_dispatch_message(rehearsal=True))
        self.assertEqual(res_reh.outcome, "permanent_rejected")
        self.assertEqual(res_reh.reason, "rehearsal_guard")

        # 4. Redirects (302) are rejected rather than followed.
        self.server.scripted_post.append(
            ScriptedHttpAction(
                status=302,
                json_body={},
                headers={"Location": "https://evil.example/steal-auth"},
            )
        )
        res_redir = transport.send(_sample_dispatch_message())
        self.assertEqual(res_redir.outcome, "transient_failed")
        self.assertEqual(res_redir.reason, "sms_redirect_rejected")
        self.assertEqual(res_redir.http_status, 302)

    def test_twilio_send_rotation_errors_and_post_send_unknown_outcome(self) -> None:
        expected_v1 = "Basic " + base64.b64encode(
            f"{TWILIO_ACCOUNT_SID}:{SENTINEL_AUTH_SECRET}".encode()
        ).decode("ascii")
        self.server.expected_auth = expected_v1
        transport = SmsNoticeTransport(self._twilio_settings())

        # 1. Accepted send maps to provider_accepted (never delivery_confirmed).
        res_ok = transport.send(
            _sample_dispatch_message(
                destination=SENTINEL_PHONE,
                portal_url="https://portal.example.test",
            )
        )
        self.assertEqual(res_ok.outcome, "provider_accepted")
        self.assertEqual(res_ok.reason, "twilio_queued")
        self.assertEqual(res_ok.http_status, 201)
        assert res_ok.provider_ref is not None
        self.assertTrue(res_ok.provider_ref.startswith("SM"))
        last_req = self.server.requests[-1]
        self.assertEqual(
            last_req.path,
            f"/2010-04-01/Accounts/{TWILIO_ACCOUNT_SID}/Messages.json",
        )
        form = {k: v[0] for k, v in parse_qs(last_req.body.decode("utf-8")).items()}
        self.assertEqual(form["To"], SENTINEL_PHONE)
        self.assertEqual(form["From"], TWILIO_FROM_NUMBER)
        self.assertIn("https://portal.example.test", form["Body"])

        # 2. Live credential rotation (API Key SID + new secret) without recreating transport.
        api_key_sid = "SK" + "9" * 32
        rotated_secret = "RotatedTwilioApiKeySecret-445566!"
        write_sms_credentials_file(
            self.creds_path,
            rotated_secret,
            auth_username=api_key_sid,
            webhook_secret=SENTINEL_WEBHOOK_SECRET,
            credential_id="c2",
        )
        self.server.expected_auth = "Basic " + base64.b64encode(
            f"{api_key_sid}:{rotated_secret}".encode()
        ).decode("ascii")
        res_rot = transport.send(_sample_dispatch_message(destination="+5491155551234"))
        self.assertEqual(res_rot.outcome, "provider_accepted")

        # 3. Error mappings (429 Retry-After, 503, 21610 STOP, 21211, 30003, drop).
        self.server.scripted_post.extend(
            [
                ScriptedHttpAction(
                    status=429,
                    json_body={"code": 20429, "message": "Too Many Requests"},
                    headers={"Retry-After": "45"},
                ),
                ScriptedHttpAction(status=503, json_body={"message": "Unavailable"}),
                ScriptedHttpAction(
                    status=400,
                    json_body={
                        "code": 21610,
                        "message": f"Attempt to send to unsubscribed recipient {SENTINEL_PHONE}",
                    },
                ),
                ScriptedHttpAction(
                    status=400,
                    json_body={
                        "code": 21211,
                        "message": f"The 'To' number {SENTINEL_PHONE} is not valid",
                    },
                ),
                ScriptedHttpAction(
                    status=400,
                    json_body={"code": 30003, "message": "Unreachable handset"},
                ),
                ScriptedHttpAction(drop_after_read=True),
            ]
        )

        res_429 = transport.send(_sample_dispatch_message())
        self.assertEqual(res_429.outcome, "transient_failed")
        self.assertEqual(res_429.reason, "twilio_rate_limited")
        self.assertEqual(res_429.retry_after_seconds, 45)

        res_503 = transport.send(_sample_dispatch_message())
        self.assertEqual(res_503.outcome, "transient_failed")
        self.assertEqual(res_503.reason, "twilio_http_503")

        res_stop = transport.send(_sample_dispatch_message())
        self.assertEqual(res_stop.outcome, "permanent_rejected")
        self.assertEqual(res_stop.reason, "sms_recipient_opted_out")
        self.assertEqual(
            res_stop.record_provider_suppression, ("provider_opt_out", "sms_stop")
        )
        self.assertNotIn(SENTINEL_PHONE, res_stop.reason or "")

        # trust_provider_invalid_number=False (default): 21211 does not suppress.
        res_21211 = transport.send(_sample_dispatch_message())
        self.assertEqual(res_21211.outcome, "permanent_rejected")
        self.assertEqual(res_21211.reason, "twilio_21211")
        self.assertIsNone(res_21211.record_provider_suppression)
        self.assertNotIn(SENTINEL_PHONE, res_21211.reason or "")

        res_30003 = transport.send(_sample_dispatch_message())
        self.assertEqual(res_30003.outcome, "transient_failed")
        self.assertEqual(res_30003.reason, "twilio_30003")
        self.assertIsNone(res_30003.record_provider_suppression)

        # Post-send connection drop maps strictly to unknown_outcome.
        res_lost = transport.send(_sample_dispatch_message())
        self.assertEqual(res_lost.outcome, "unknown_outcome")
        self.assertEqual(res_lost.reason, "sms_response_lost")
        self.assertIsNone(res_lost.provider_ref)

        # trust_provider_invalid_number=True records hard_bounce on 21614/30006.
        self.server.scripted_post.append(
            ScriptedHttpAction(
                status=400,
                json_body={"code": 21614, "message": "Not a mobile number"},
            )
        )
        trust_transport = SmsNoticeTransport(
            self._twilio_settings(trust_provider_invalid_number=True)
        )
        res_21614 = trust_transport.send(_sample_dispatch_message())
        self.assertEqual(res_21614.outcome, "permanent_rejected")
        self.assertEqual(
            res_21614.record_provider_suppression,
            ("provider_hard_bounce", "hard_bounce"),
        )

        # Twilio outbound reconcile() maps terminal undelivered (30003) without suppression
        # and terminal failed (21610) with sms_stop suppression.
        sid_30003 = "SM" + "3" * 32
        self.server.twilio_messages[sid_30003] = {
            "sid": sid_30003,
            "account_sid": TWILIO_ACCOUNT_SID,
            "status": "undelivered",
            "error_code": 30003,
        }
        rec_30003 = transport.reconcile(
            organization_id="1" * 32,
            channel="sms",
            idempotency_key="k-30003",
            provider_ref=sid_30003,
        )
        assert rec_30003 is not None
        self.assertEqual(rec_30003.outcome, "permanent_rejected")
        self.assertEqual(rec_30003.reason, "twilio_30003")
        self.assertIsNone(rec_30003.record_provider_suppression)

        sid_21610 = "SM" + "4" * 32
        self.server.twilio_messages[sid_21610] = {
            "sid": sid_21610,
            "account_sid": TWILIO_ACCOUNT_SID,
            "status": "failed",
            "error_code": 21610,
        }
        rec_21610 = transport.reconcile(
            organization_id="1" * 32,
            channel="sms",
            idempotency_key="k-21610",
            provider_ref=sid_21610,
        )
        assert rec_21610 is not None
        self.assertEqual(rec_21610.outcome, "permanent_rejected")
        self.assertEqual(rec_21610.reason, "sms_recipient_opted_out")
        self.assertEqual(
            rec_21610.record_provider_suppression, ("provider_opt_out", "sms_stop")
        )

        # Missing credentials file fails closed without crashing or leaking PII/secrets in logs.
        self.creds_path.unlink()
        with self.assertLogs("commercial.reward_sms", level=logging.WARNING) as cm:
            res_no_creds = transport.send(_sample_dispatch_message())
        self.assertEqual(res_no_creds.outcome, "transient_failed")
        self.assertEqual(res_no_creds.reason, "sms_credentials_unavailable")
        log_blob = "\n".join(cm.output)
        self.assertNotIn(SENTINEL_PHONE, log_blob)
        self.assertNotIn(SENTINEL_AUTH_SECRET, log_blob)
        self.assertNotIn(SENTINEL_WEBHOOK_SECRET, log_blob)

    def test_generic_https_idempotency_and_outbound_reconcile(self) -> None:
        self.server.expected_auth = f"Bearer {SENTINEL_AUTH_SECRET}"
        sms_cfg = self._generic_settings(gsm7_cost_optimize=True, max_segments=1)
        transport = SmsNoticeTransport(sms_cfg)

        # Drop response after POST read -> unknown_outcome with deterministic client_ref.
        msg = _sample_dispatch_message(language="es-UY")
        self.server.scripted_post.append(ScriptedHttpAction(drop_after_read=True))
        res_lost = transport.send(msg)
        self.assertEqual(res_lost.outcome, "unknown_outcome")
        self.assertEqual(res_lost.reason, "sms_response_lost")
        expected_ref = f"sms:{msg.idempotency_key[:32]}"
        self.assertEqual(res_lost.provider_ref, expected_ref)

        # Verify request sent Idempotency-Key header and GSM-7 optimized 1-segment JSON.
        req = self.server.requests[-1]
        self.assertEqual(req.headers["idempotency-key"], msg.idempotency_key)
        req_json = json.loads(req.body.decode("utf-8"))
        self.assertEqual(req_json["encoding"], "gsm7")
        self.assertEqual(req_json["segments"], 1)
        self.assertEqual(req_json["client_ref"], expected_ref)

        # Simulate gateway having actually delivered the SMS; reconcile() polls outbound.
        self.server.generic_messages[msg.idempotency_key] = {
            "provider_ref": expected_ref,
            "status": "delivered",
        }
        polled = transport.reconcile(
            organization_id=msg.organization_id,
            channel="sms",
            idempotency_key=msg.idempotency_key,
            provider_ref=expected_ref,
        )
        assert polled is not None
        self.assertEqual(polled.outcome, "delivery_confirmed")
        self.assertEqual(polled.provider_ref, expected_ref)


class TestSmsEndToEndAndCallbacks(PortalFixture):
    """End-to-end tests: API wiring, outbound polling, STOP/START, OTP, zero PII, offline POS."""

    def setUp(self) -> None:
        super().setUp()
        self._sms_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._sms_tmp.cleanup)
        self.sms_root = Path(self._sms_tmp.name)
        self.ca_path, cert_path, key_path, _ = _generate_loopback_pki(self.sms_root)
        self.server = LocalHttpsSmsServer(cert_path, key_path)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.creds_path = self.sms_root / "sms-creds.json"
        write_sms_credentials_file(
            self.creds_path,
            SENTINEL_AUTH_SECRET,
            webhook_secret=SENTINEL_WEBHOOK_SECRET,
            credential_id="c1",
        )
        self.keyring = _make_keyring("k1")
        self.deliveries: list[VerificationDelivery] = []
        self._configure_sms(self._twilio_settings())

    def _twilio_settings(self, **overrides: Any) -> SmsSettings:
        params: dict[str, Any] = {
            "provider": "twilio_v2010",
            "provider_name": "sms",
            "maturity": "locally_tested",
            "base_url": self.server.base_url,
            "ca_file": self.ca_path,
            "account_sid": TWILIO_ACCOUNT_SID,
            "messaging_service_sid": TWILIO_SERVICE_SID,
            "credentials_file": self.creds_path,
            "timeout_seconds": 3,
            "max_segments": 2,
        }
        params.update(overrides)
        return SmsSettings(**params)

    def _configure_sms(self, sms: SmsSettings) -> None:
        self.config = self.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring=self.keyring,
                sms=sms,
            )
        )
        self.staff = self.login(settings=self.config)
        self.portal = self.enterContext(
            TestClient(
                portal.create_app(
                    self.config,
                    verification_sender=self.deliveries.append,
                ),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )

    def _new_portal_member(
        self,
        number: str,
        name: str,
        *,
        use_live_portal_sender: bool = False,
    ) -> tuple[TestClient, str]:
        invitation = self.staff_action("invite")["code"]
        app = (
            portal.create_app(self.config)
            if use_live_portal_sender
            else portal.create_app(
                self.config, verification_sender=self.deliveries.append
            )
        )
        client = self.enterContext(
            TestClient(app, base_url=PORTAL, headers={"Origin": PORTAL})
        )
        reg = client.post(
            ROOT + "register",
            json=dict(
                number=number,
                password=PASSWORD,
                code=invitation,
                consent=True,
                profile=dict(name=name, language="es-UY"),
                visits=False,
            ),
        )
        self.assertEqual(reg.status_code, 200, reg.text)
        client.headers["X-CSRF-Token"] = reg.json()["csrf"]
        joined = client.post(
            ROOT + "account",
            json=dict(
                action="join",
                version=1,
                confirmed=True,
                segmentation=True,
            ),
        )
        self.assertEqual(joined.status_code, 200, joined.text)
        with self.db.transaction() as conn:
            cust_id = str(
                conn.execute(
                    "SELECT customer_id FROM portal_account WHERE number=?",
                    (number,),
                ).fetchone()[0]
            )
        return client, cust_id

    def _pcall(
        self, client: TestClient, action: str, status: int = 200, **fields: Any
    ) -> Row:
        resp = client.post(ROOT + "account", json=dict(action=action, **fields))
        self.assertEqual(resp.status_code, status, resp.text)
        return dict(resp.json())

    def _buy(self, client: TestClient, amount: int) -> Row:
        code = self._pcall(client, "present")["code"]
        preview = self.staff_action("preview", amount=amount, code=code)
        return self.staff_action(
            "purchase",
            amount=amount,
            expected_points=preview["points"],
            code=code,
            version=preview["version"],
            program_version=1,
            payments={"cash": amount},
        )

    def _notice_read(self, action: str, status: int = 200, **fields: Any) -> Row:
        resp = self.staff.post(
            ROOT + "rewards/notices/read",
            json={"action": action, "branch_id": self.branch_id, **fields},
        )
        self.assertEqual(resp.status_code, status, resp.text)
        return dict(resp.json())

    def _notice_write(self, action: str, status: int = 200, **fields: Any) -> Row:
        resp = self.staff.post(
            ROOT + "rewards/notices/write",
            headers={"Idempotency-Key": str(uuid4())},
            json={"action": action, "branch_id": self.branch_id, **fields},
        )
        self.assertEqual(resp.status_code, status, resp.text)
        return dict(resp.json())

    def _seed_available_sms_notice(
        self,
        *,
        include_verified_email: bool = False,
        delivery_strategy: str = "preferred_with_fallback",
    ) -> tuple[TestClient, str, str, str]:
        self.prepare()
        client, cust_id = self._new_portal_member("44" * 8, "Lucia")
        self._pcall(
            client,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Lucia",
            phone=SENTINEL_PHONE,
            whatsapp_available=False,
            email=SENTINEL_EMAIL if include_verified_email else None,
            timezone="America/Montevideo",
            preferred_channel="sms",
        )
        self.deliveries.clear()
        req_p = self._pcall(
            client,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="sms",
        )
        self._pcall(
            client,
            "contact_verify_confirm",
            challenge_id=req_p["challenge_id"],
            code=self.deliveries[-1].code,
        )
        consent_channels: list[str] = ["sms"]
        if include_verified_email:
            self.deliveries.clear()
            req_e = self._pcall(
                client,
                "contact_verify_request",
                password=PASSWORD,
                destination_type="email",
                channel="email",
            )
            self._pcall(
                client,
                "contact_verify_confirm",
                challenge_id=req_e["challenge_id"],
                code=self.deliveries[-1].code,
            )
            consent_channels.append("email")
        self._pcall(
            client,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                {
                    "purpose": "award_available",
                    "channel": ch,
                    "granted": True,
                    "notice_version": contact_preferences.NOTICE_VERSIONS[
                        "award_available"
                    ],
                    "expected_version": 0,
                }
                for ch in consent_channels
            ],
        )

        # Enable live SMS policy (rehearsal=False, quiet hours disabled).
        pol = self._notice_read("policy")["policy"]
        self._notice_write(
            "configure_policy",
            version=pol["version"],
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            sms_enabled=True,
            email_enabled=include_verified_email,
            quiet_start_hour=0,
            quiet_end_hour=0,
        )

        # Launch campaign with automatic notice dispatch, buy, and close.
        cid = str(
            command(
                self,
                "draft",
                rules={
                    **edition(),
                    "manual": False,
                    "budget": 10,
                    "notice_mode": "automatic",
                    "delivery_strategy": delivery_strategy,
                    "prizes": [dict(reward="tea", kind="place", threshold=1, cost=10)],
                },
            )["id"]
        )
        self._campaign_id = cid
        command(self, "simulate", id=cid, version=1)
        command(self, "approve", id=cid, version=2)
        self._buy(client, 100000)
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        self._closed_ts = due + 1
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = self._closed_ts
            command(self, "close", id=cid, version=3)

        queue = self._notice_read("queue")
        self.assertEqual(len(queue["items"]), 1)
        notice_id = str(queue["items"][0]["id"])
        with self.db.transaction() as conn:
            inst_id = reward_notices.read_installation_id(conn)
        assert inst_id is not None
        return client, cust_id, notice_id, inst_id

    def test_e2e_api_wiring_outbound_polling_callbacks_and_zero_pii(self) -> None:
        _, _, notice_id, inst_id = self._seed_available_sms_notice()

        # Verify api.create_app auto-wires SmsNoticeTransport from Settings.sms.
        metrics = self._notice_read("metrics")
        sms_ch = metrics["channels"]["sms"]
        self.assertTrue(sms_ch["configured"])
        self.assertTrue(sms_ch["enabled"])
        self.assertEqual(sms_ch["maturity"], "locally_tested")
        self.assertEqual(sms_ch["adapter"], "sms")

        # Owner dispatches notice manually via API -> hits local TLS Twilio gateway.
        det_before = self._notice_read("detail", notice_id=notice_id)
        dispatch_res = self._notice_write(
            "dispatch_now", notice_id=notice_id, version=det_before["version"]
        )
        self.assertEqual(dispatch_res["state"], "provider_accepted")

        det_after = self._notice_read("detail", notice_id=notice_id)
        sms_disp = det_after["dispatches"][0]
        sid = str(sms_disp["provider_ref"])
        self.assertTrue(sid.startswith("SM"))
        self.assertEqual(sms_disp["state"], "provider_accepted")

        # Mark delivered on mock Twilio gateway and poll outbound (no inbound port).
        self.server.twilio_messages[sid]["status"] = "delivered"
        service = Service(self.config)
        applied = poll_accepted_sms_dispatches(service)
        self.assertEqual(applied, 1)

        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT state, confirmed_ts FROM reward_notice_dispatch WHERE notice_id=?",
                (notice_id,),
            ).fetchone()
            self.assertEqual(str(row["state"]), "delivery_confirmed")
            self.assertIsNotNone(row["confirmed_ts"])

        # Signed Twilio duplicate & out-of-order callbacks are safely ignored.
        cb_url = "https://hooks.example.test/twilio/status"
        cb_params_dup = {
            "AccountSid": TWILIO_ACCOUNT_SID,
            "MessageSid": sid,
            "MessageStatus": "delivered",
        }
        cb_sig_dup = _sign_twilio(cb_url, cb_params_dup, SENTINEL_WEBHOOK_SECRET)
        self.assertTrue(
            verify_twilio_signature(
                cb_url,
                cb_params_dup,
                cb_sig_dup,
                SENTINEL_WEBHOOK_SECRET.encode("utf-8"),
            )
        )
        now_ts = int(time.time())
        with self.db.transaction(write=True) as conn:
            res_dup = apply_verified_sms_status_callback_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                signature=cb_sig_dup,
                callback_ts=now_ts,
                now_ts=now_ts,
                url=cb_url,
                form_params=cb_params_dup,
            )
            self.assertFalse(res_dup["applied"])
            self.assertEqual(res_dup["reason"], "duplicate_callback")

            cb_params_old = {
                "AccountSid": TWILIO_ACCOUNT_SID,
                "MessageSid": sid,
                "MessageStatus": "sent",
            }
            res_old = apply_verified_sms_status_callback_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                signature=_sign_twilio(cb_url, cb_params_old, SENTINEL_WEBHOOK_SECRET),
                callback_ts=now_ts,
                now_ts=now_ts,
                url=cb_url,
                form_params=cb_params_old,
            )
            self.assertFalse(res_old["applied"])
            self.assertEqual(res_old["reason"], "out_of_order")

            with self.assertRaises(Refusal) as err_sig:
                apply_verified_sms_status_callback_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id=inst_id,
                    signature="invalid-sig",
                    callback_ts=now_ts,
                    now_ts=now_ts,
                    url=cb_url,
                    form_params=cb_params_dup,
                )
            self.assertEqual(err_sig.exception.code, "invalid_signature")

            with self.assertRaises(Refusal) as err_stale:
                apply_verified_sms_status_callback_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id=inst_id,
                    signature=cb_sig_dup,
                    callback_ts=now_ts - 600,
                    now_ts=now_ts,
                    url=cb_url,
                    form_params=cb_params_dup,
                )
            self.assertEqual(err_stale.exception.code, "stale_callback")

            bad_acct_params = {
                "AccountSid": "AC" + "f" * 32,
                "MessageSid": sid,
                "MessageStatus": "delivered",
            }
            with self.assertRaises(Refusal) as err_acct:
                apply_verified_sms_status_callback_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id=inst_id,
                    signature=_sign_twilio(
                        cb_url, bad_acct_params, SENTINEL_WEBHOOK_SECRET
                    ),
                    callback_ts=now_ts,
                    now_ts=now_ts,
                    url=cb_url,
                    form_params=bad_acct_params,
                )
            self.assertEqual(err_acct.exception.code, "account_mismatch")

            with self.assertRaises(Refusal) as err_inst:
                apply_verified_sms_status_callback_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id="0" * 32,
                    signature=cb_sig_dup,
                    callback_ts=now_ts,
                    now_ts=now_ts,
                    url=cb_url,
                    form_params=cb_params_dup,
                )
            self.assertEqual(err_inst.exception.code, "installation_mismatch")

            # API Key credentials without dedicated webhook_secret fail closed on callbacks.
            api_key_only_creds = self.sms_root / "api-key-only.json"
            write_sms_credentials_file(
                api_key_only_creds,
                "ApiKeySecret-Only-123456!",
                auth_username="SK" + "8" * 32,
                webhook_secret=None,
                credential_id="c3",
            )
            cfg_no_wh = self.config.model_copy(
                update={
                    "sms": self._twilio_settings(credentials_file=api_key_only_creds)
                }
            )
            with self.assertRaises(Refusal) as err_wh:
                apply_verified_sms_status_callback_in_tx(
                    conn,
                    cfg_no_wh,
                    organization_id=self.org,
                    installation_id=inst_id,
                    signature=cb_sig_dup,
                    callback_ts=now_ts,
                    now_ts=now_ts,
                    url=cb_url,
                    form_params=cb_params_dup,
                )
            self.assertEqual(err_wh.exception.code, "sms_credentials_unavailable")

        # Zero PII or secrets anywhere in SQLite reward_notice* or audit tables.
        with self.db.transaction() as conn:
            for table in (
                "reward_notice",
                "reward_notice_dispatch",
                "reward_notice_attempt",
                "reward_notice_event",
                "reward_portal_notice",
                "audit",
            ):
                rows = conn.execute(f"SELECT * FROM {table}").fetchall()
                blob = json.dumps([dict(r) for r in rows])
                self.assertNotIn(SENTINEL_PHONE, blob, f"Phone leaked in {table}")
                self.assertNotIn(
                    SENTINEL_AUTH_SECRET, blob, f"Secret leaked in {table}"
                )
                self.assertNotIn(
                    SENTINEL_WEBHOOK_SECRET, blob, f"Webhook secret leaked in {table}"
                )

    def test_twilio_21610_opt_out_suppresses_and_falls_back_to_email(self) -> None:
        _, cust_id, notice_id, _ = self._seed_available_sms_notice(
            include_verified_email=True,
            delivery_strategy="preferred_with_fallback",
        )

        # Script Twilio 21610 (recipient unsubscribed) on SMS dispatch.
        self.server.scripted_post.append(
            ScriptedHttpAction(
                status=400,
                json_body={
                    "code": 21610,
                    "message": f"Attempt to send to unsubscribed recipient {SENTINEL_PHONE}",
                },
            )
        )
        fake_email = FakeTransport(name="fake-email")
        sms_transport = reward_sms.sms_transport_from_settings(self.config)
        assert sms_transport is not None
        transports: dict[ExternalChannel, NoticeTransport] = {
            "sms": sms_transport,
            "email": fake_email,
        }
        service = Service(self.config)

        # Tick 1: SMS rejected with 21610 -> sms_stop recorded + email fallback queued.
        self.assertEqual(
            reward_notices.dispatch_batch(
                service, transports=transports, now_fn=lambda: self._closed_ts + 5
            ),
            1,
        )
        with self.db.transaction() as conn:
            elig = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "sms",
            )
            self.assertFalse(elig.eligible)
            self.assertEqual(elig.reason, "provider_suppressed")
            dispatches = conn.execute(
                "SELECT channel, state, last_reason FROM reward_notice_dispatch WHERE notice_id=? ORDER BY priority",
                (notice_id,),
            ).fetchall()
            self.assertEqual(len(dispatches), 2)
            self.assertEqual(str(dispatches[0]["channel"]), "sms")
            self.assertEqual(str(dispatches[0]["state"]), "permanent_rejected")
            self.assertEqual(
                str(dispatches[0]["last_reason"]), "sms_recipient_opted_out"
            )
            self.assertEqual(str(dispatches[1]["channel"]), "email")
            self.assertEqual(str(dispatches[1]["state"]), "queued")

        # Tick 2: Authorized fallback email dispatches cleanly.
        self.assertEqual(
            reward_notices.dispatch_batch(
                service, transports=transports, now_fn=lambda: self._closed_ts + 10
            ),
            1,
        )
        self.assertEqual(len(fake_email.sent), 1)
        self.assertEqual(fake_email.sent[0].destination, SENTINEL_EMAIL)

    def test_verified_stop_cancels_queued_sms_and_start_never_auto_consents(
        self,
    ) -> None:
        _, cust_id, notice_id, inst_id = self._seed_available_sms_notice()

        with self.db.transaction() as conn:
            d_before = conn.execute(
                "SELECT state FROM reward_notice_dispatch WHERE notice_id=?",
                (notice_id,),
            ).fetchone()
            self.assertEqual(str(d_before["state"]), "queued")

        # Signed Twilio STOP inbound webhook (Spanish "BAJA" + OptOutType STOP).
        hook_url = "https://hooks.example.test/twilio/inbound"
        stop_params = {
            "AccountSid": TWILIO_ACCOUNT_SID,
            "From": SENTINEL_PHONE,
            "Body": "BAJA",
            "OptOutType": "STOP",
            "MessageSid": "SM" + "c" * 32,
        }
        now_ts = int(time.time())
        with self.db.transaction(write=True) as conn:
            stop_res = apply_verified_sms_opt_out_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                signature=_sign_twilio(hook_url, stop_params, SENTINEL_WEBHOOK_SECRET),
                callback_ts=now_ts,
                now_ts=now_ts,
                url=hook_url,
                form_params=stop_params,
            )
        self.assertEqual(stop_res["action"], "stop")
        self.assertEqual(stop_res["matched_customers"], 1)
        self.assertGreaterEqual(stop_res["revoked_consents"], 1)
        self.assertEqual(stop_res["cancelled_dispatches"], 1)
        self.assertNotIn(SENTINEL_PHONE, json.dumps(stop_res))

        # Queued SMS dispatch cancelled, while award and local portal inbox stay intact!
        with self.db.transaction() as conn:
            d_after = conn.execute(
                "SELECT state, last_reason FROM reward_notice_dispatch WHERE notice_id=?",
                (notice_id,),
            ).fetchone()
            self.assertEqual(str(d_after["state"]), "cancelled")
            self.assertEqual(str(d_after["last_reason"]), "provider_suppressed")
            portal_notice = conn.execute(
                "SELECT status FROM reward_portal_notice WHERE customer_id=?",
                (cust_id,),
            ).fetchone()
            self.assertEqual(str(portal_notice["status"]), "active")
            award = conn.execute("SELECT state FROM campaign_award").fetchone()
            self.assertEqual(str(award["state"]), "available")
            elig_stop = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "sms",
            )
            self.assertFalse(elig_stop.eligible)
            self.assertEqual(elig_stop.reason, "provider_suppressed")

        # Verified START lifts suppression ONLY; never auto-grants consent!
        start_params = {
            "AccountSid": TWILIO_ACCOUNT_SID,
            "From": SENTINEL_PHONE,
            "Body": "START",
            "OptOutType": "START",
            "MessageSid": "SM" + "d" * 32,
        }
        with self.db.transaction(write=True) as conn:
            start_res = apply_verified_sms_opt_out_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                signature=_sign_twilio(hook_url, start_params, SENTINEL_WEBHOOK_SECRET),
                callback_ts=now_ts,
                now_ts=now_ts,
                url=hook_url,
                form_params=start_params,
            )
        self.assertEqual(start_res["action"], "start")
        self.assertEqual(start_res["lifted_suppressions"], 1)
        self.assertFalse(start_res["consent_auto_granted"])

        with self.db.transaction() as conn:
            elig_start = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "sms",
            )
            self.assertFalse(elig_start.eligible)
            self.assertEqual(elig_start.reason, "consent_revoked")

    def test_generic_https_signed_callbacks_and_unknown_reconcile_e2e(self) -> None:
        self.server.expected_auth = f"Bearer {SENTINEL_AUTH_SECRET}"
        self._configure_sms(
            SmsSettings(
                provider="generic_https",
                provider_name="sms",
                maturity="locally_tested",
                base_url=self.server.base_url,
                ca_file=self.ca_path,
                from_number="+59890000000",
                send_path="/v1/sms/send",
                status_path="/v1/sms/status",
                credentials_file=self.creds_path,
                timeout_seconds=3,
                max_segments=2,
            )
        )
        _, _, notice_id, inst_id = self._seed_available_sms_notice()

        # Drop POST response -> dispatch becomes unknown_outcome with deterministic ref.
        self.server.scripted_post.append(ScriptedHttpAction(drop_after_read=True))
        service = Service(self.config)
        transport = reward_sms.sms_transport_from_settings(self.config)
        assert transport is not None
        reward_notices.dispatch_batch(
            service, transports={"sms": transport}, now_fn=lambda: self._closed_ts + 5
        )

        with self.db.transaction() as conn:
            disp = conn.execute(
                "SELECT state, idempotency_key, provider_ref FROM reward_notice_dispatch WHERE notice_id=?",
                (notice_id,),
            ).fetchone()
            self.assertEqual(str(disp["state"]), "unknown_outcome")
            idem = str(disp["idempotency_key"])
            ref = str(disp["provider_ref"])
            self.assertEqual(ref, f"sms:{idem[:32]}")

        # Outbound reconciliation resolves unknown_outcome -> provider_accepted.
        self.server.generic_messages[idem] = {
            "provider_ref": ref,
            "status": "accepted",
        }
        reconciled = reward_notices.reconcile_unknown_dispatches(
            service, transports={"sms": transport}
        )
        self.assertEqual(reconciled, 1)

        # Signed generic HMAC-SHA256 status callback confirms delivery.
        now_ts = int(time.time())
        raw_cb = json.dumps({"provider_ref": ref, "status": "delivered"}).encode(
            "utf-8"
        )
        sig = _sign_generic(now_ts, raw_cb, SENTINEL_WEBHOOK_SECRET)
        self.assertTrue(
            verify_generic_sms_signature(
                now_ts,
                raw_cb,
                sig,
                SENTINEL_WEBHOOK_SECRET.encode("utf-8"),
                now_ts=now_ts,
            )
        )
        with self.db.transaction(write=True) as conn:
            cb_res = apply_verified_sms_status_callback_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                signature=sig,
                callback_ts=now_ts,
                now_ts=now_ts,
                raw_body=raw_cb,
            )
            self.assertTrue(cb_res["applied"])
            self.assertEqual(cb_res["state"], "delivery_confirmed")

        # Generic signed STOP callback also suppresses and revokes.
        raw_stop = json.dumps(
            {"from": SENTINEL_PHONE, "action": "stop", "provider_ref": "gw-stop-1"}
        ).encode("utf-8")
        with self.db.transaction(write=True) as conn:
            stop_res = apply_verified_sms_opt_out_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                signature=_sign_generic(now_ts, raw_stop, SENTINEL_WEBHOOK_SECRET),
                callback_ts=now_ts,
                now_ts=now_ts,
                raw_body=raw_stop,
            )
            self.assertEqual(stop_res["action"], "stop")
            self.assertEqual(stop_res["matched_customers"], 1)

    def test_portal_sms_otp_sender_and_channel_awareness(self) -> None:
        self.prepare()
        client, _ = self._new_portal_member(
            "55" * 8, "Titular OTP", use_live_portal_sender=True
        )
        self._pcall(
            client,
            "private_update",
            password=PASSWORD,
            version=0,
            phone=SENTINEL_PHONE,
            email=SENTINEL_EMAIL,
        )

        # Requesting email OTP while only SMS is configured stays unconfigured.
        req_email = self._pcall(
            client,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="email",
            channel="email",
        )
        with self.db.transaction() as conn:
            email_state = conn.execute(
                "SELECT dispatch_state FROM customer_contact_challenge WHERE id=?",
                (req_email["challenge_id"],),
            ).fetchone()
            self.assertEqual(str(email_state["dispatch_state"]), "unconfigured")
        self.assertEqual(len(self.server.requests), 0)

        # Requesting SMS OTP sends via local HTTPS TLS Twilio server.
        req_sms = self._pcall(
            client,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="sms",
        )
        with self.db.transaction() as conn:
            sms_state = conn.execute(
                "SELECT dispatch_state FROM customer_contact_challenge WHERE id=?",
                (req_sms["challenge_id"],),
            ).fetchone()
            self.assertEqual(str(sms_state["dispatch_state"]), "dispatched")
        self.assertEqual(len(self.server.requests), 1)
        form = {
            k: v[0]
            for k, v in parse_qs(self.server.requests[0].body.decode("utf-8")).items()
        }
        self.assertEqual(form["To"], SENTINEL_PHONE)
        self.assertEqual(form["MessagingServiceSid"], TWILIO_SERVICE_SID)
        match = re.search(r"\b([0-9]{6})\b", form["Body"])
        self.assertIsNotNone(match, form["Body"])
        assert match is not None

        conf = self._pcall(
            client,
            "contact_verify_confirm",
            challenge_id=req_sms["challenge_id"],
            code=match.group(1),
        )
        self.assertTrue(conf["verified"])

    def test_offline_sms_gateway_never_blocks_pos_portal_or_delivery(self) -> None:
        client, _, notice_id, _ = self._seed_available_sms_notice()

        # Shut down the SMS HTTPS server completely (offline outage).
        self.server.stop()

        # 1. Outbox dispatch records transient_failed cleanly without crashing.
        service = Service(self.config)
        sms_transport = reward_sms.sms_transport_from_settings(self.config)
        assert sms_transport is not None
        self.assertEqual(
            reward_notices.dispatch_batch(
                service,
                transports={"sms": sms_transport},
                now_fn=lambda: self._closed_ts + 5,
            ),
            1,
        )
        with self.db.transaction() as conn:
            disp = conn.execute(
                "SELECT state, last_reason FROM reward_notice_dispatch WHERE notice_id=?",
                (notice_id,),
            ).fetchone()
            self.assertEqual(str(disp["state"]), "transient_failed")
            self.assertEqual(str(disp["last_reason"]), "sms_connection_error")

        # 2. POS checkout still succeeds immediately offline.
        sale = self._buy(client, 50000)
        self.assertEqual(sale["action"], "purchase")
        self.assertTrue(sale["id"])

        # 3. Portal inbox, wallet proof, and counter delivery still work 100% offline.
        inbox = self._pcall(client, "reward_notices_list")
        self.assertEqual(len(inbox["items"]), 1)

        view = self._pcall(client, "view")
        award = view["campaigns"][0]["awards"][0]
        self.assertEqual(award["state"], "available")
        proof = str(award["proof"])
        self.assertTrue(proof)

        deliver = command(
            self,
            "deliver",
            id=self._campaign_id,
            version=4,
            award=award["id"],
            proof=proof,
        )
        self.assertTrue(deliver["receipt"])

        # After redemption, the pending transient_failed SMS dispatch is auto-cancelled.
        with self.db.transaction() as conn:
            disp_after = conn.execute(
                "SELECT state, last_reason FROM reward_notice_dispatch WHERE notice_id=?",
                (notice_id,),
            ).fetchone()
            self.assertEqual(str(disp_after["state"]), "cancelled")
            self.assertEqual(str(disp_after["last_reason"]), "award_redeemed")

    def _callback_client(self) -> TestClient:
        settings = self.config.model_copy(update={"callback_origin": HOOKS})
        return self.enterContext(TestClient(callbacks.create_app(settings)))

    def _suppressed(self) -> int:
        with self.db.transaction() as conn:
            return int(
                conn.execute(
                    "SELECT count(*) FROM customer_contact_suppression WHERE channel='sms'"
                ).fetchone()[0]
            )

    def test_callback_server_applies_only_signed_events(self) -> None:
        _, _, notice_id, _ = self._seed_available_sms_notice()
        version = self._notice_read("detail", notice_id=notice_id)["version"]
        self._notice_write("dispatch_now", notice_id=notice_id, version=version)
        sid = self._notice_read("detail", notice_id=notice_id)["dispatches"][0][
            "provider_ref"
        ]
        client = self._callback_client()

        def send(path: str, key: str = SENTINEL_WEBHOOK_SECRET, **form: str) -> int:
            fields = {"AccountSid": TWILIO_ACCOUNT_SID, **form}
            signature = _sign_twilio(HOOKS + path, fields, key)
            return client.post(
                path, data=fields, headers={"X-Twilio-Signature": signature}
            ).status_code

        def state() -> str:
            return str(self._notice_read("detail", notice_id=notice_id)["state"])

        delivered = {"MessageSid": sid, "MessageStatus": "delivered"}
        self.assertEqual(send(callbacks.SMS_STATUS, "forged", **delivered), 403)
        self.assertEqual(state(), "provider_accepted")
        # The result of a verification code belongs to no notice
        other = {**delivered, "MessageSid": "SM" + "0" * 32}
        self.assertEqual(send(callbacks.SMS_STATUS, **other), 204)
        self.assertEqual(state(), "provider_accepted")
        for _ in range(2):
            self.assertEqual(send(callbacks.SMS_STATUS, **delivered), 204)
        self.assertEqual(state(), "delivery_confirmed")

        before = self._suppressed()
        reply = {"MessageSid": "SM" + "1" * 32, "From": SENTINEL_PHONE}
        self.assertEqual(
            send(callbacks.SMS_MESSAGES, Body="gracias ñandú", **reply), 204
        )
        self.assertEqual(
            send(callbacks.SMS_MESSAGES, "forged", Body="STOP", **reply), 403
        )
        self.assertEqual(self._suppressed(), before)
        self.assertEqual(send(callbacks.SMS_MESSAGES, Body="STOP", **reply), 204)
        self.assertEqual(self._suppressed(), before + 1)

        self.assertEqual(
            client.post(callbacks.SMS_STATUS, content=b"x" * 70_000).status_code, 413
        )
        self.assertEqual(client.post(callbacks.WHATSAPP).status_code, 404)
        self.assertEqual(client.get("/api/v1/session").status_code, 404)

    def test_callback_server_needs_matching_configuration(self) -> None:
        hooks = {"callback_origin": HOOKS}
        elsewhere = self._twilio_settings(
            status_callback_url="https://other.example.org/callbacks/sms/status"
        )
        for changes in ({}, {**hooks, "sms": None}, {**hooks, "sms": elsewhere}):
            with self.assertRaises(ValueError):
                callbacks.create_app(self.config.model_copy(update=changes))

    def _fallback(self, transport: FakeTransport) -> list[Row]:
        """Run the last allowed SMS attempt and return every dispatch."""
        _, _, notice_id, _ = self._seed_available_sms_notice(
            include_verified_email=True
        )
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice_dispatch SET attempt_count=max_attempts-1"
            )
        reward_notices.dispatch_batch(
            Service(self.config),
            transports={"sms": transport, "email": FakeTransport("mail")},
            now_fn=lambda: self._closed_ts + 60,
        )
        detail = self._notice_read("detail", notice_id=notice_id)
        return list(detail["dispatches"])

    def test_exhausted_retries_use_the_next_authorized_channel(self) -> None:
        busy = TransportResult(
            outcome="transient_failed", provider_name="sms", reason="busy"
        )
        found = self._fallback(FakeTransport("sms", [busy]))
        self.assertEqual(
            [(d["channel"], d["state"], d["last_reason"]) for d in found],
            [
                ("sms", "expired", "retry_budget_exhausted"),
                ("email", "queued", "fallback_after_retry_budget_exhausted"),
            ],
        )

    def test_uncertain_result_never_uses_another_channel(self) -> None:
        lost = TransportResult(
            outcome="unknown_outcome", provider_name="sms", reason="lost"
        )
        found = self._fallback(FakeTransport("sms", [lost]))
        self.assertEqual([d["state"] for d in found], ["unknown_outcome"])

    def test_disabled_channel_uses_the_next_authorized_one(self) -> None:
        _, _, notice_id, _ = self._seed_available_sms_notice(
            include_verified_email=True
        )
        policy = self._notice_read("policy")["policy"]
        self._notice_write(
            "configure_policy",
            version=policy["version"],
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            sms_enabled=False,
            email_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=0,
        )
        sms = FakeTransport("sms")
        reward_notices.dispatch_batch(
            Service(self.config),
            transports={"sms": sms, "email": FakeTransport("mail")},
            now_fn=lambda: self._closed_ts + 60,
        )
        found = self._notice_read("detail", notice_id=notice_id)["dispatches"]
        self.assertEqual(
            [(d["channel"], d["state"]) for d in found],
            [("sms", "cancelled"), ("email", "queued")],
        )
        self.assertEqual(sms.sent, [])

    def test_polling_gives_every_dispatch_a_turn(self) -> None:
        busy = TransportResult(
            outcome="permanent_rejected", provider_name="sms", reason="busy"
        )
        self._fallback(FakeTransport("sms", [busy]))
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE reward_notice_dispatch"
                " SET state='unknown_outcome', provider_ref=channel"
            )
        silent = FakeTransport("any")
        cursor = reward_notices.PollCursor()
        for _ in range(5):
            reward_notices.reconcile_unknown_dispatches(
                Service(self.config),
                transports={"sms": silent, "email": silent},
                max_batch=1,
                cursor=cursor,
            )
        asked = [call[1] for call in silent.reconcile_calls]
        self.assertEqual({"sms", "email"}, set(asked[:2]))
        self.assertGreaterEqual(len(asked), 4)


if __name__ == "__main__":
    unittest.main()
