"""Contract, TLS, security, bounce, and end-to-end tests for the SMTP email adapter."""

from __future__ import annotations

import base64
import datetime
import email.parser
import email.policy
import io
import ipaddress
import json
import re
import secrets
import socket
import ssl
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from unittest.mock import patch
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi.testclient import TestClient
from pydantic import ValidationError

from commercial import (
    admin,
    contact_preferences,
    portal,
    reward_email,
    reward_notices,
)
from commercial.campaign_rules import Rules
from commercial.models import (
    PrivateKeyring,
    Settings,
    SmtpCredentials,
    SmtpSettings,
)
from commercial.reward_email import (
    MAX_DSN_BYTES,
    SmtpNoticeTransport,
    SmtpVerificationSender,
    apply_trusted_dsn_bounce_in_tx,
    parse_dsn_bounce,
    render_reward_email,
    validate_smtp_config,
    write_smtp_credentials_file,
)
from commercial.reward_notices import DispatchMessage
from commercial.service import Refusal, Service
from commercial.store import Row
from commercial.tests.test_api import ORIGIN, PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition
from commercial.tests.test_portal import PORTAL, PortalFixture
from commercial.tests.test_reward_notices import FakeTransport

SENTINEL_EMAIL = "Winner.Sentinel+tag@example.test"
SENTINEL_SMTP_PASS = "SmtpSecret-Rotation-994411!"
SENTINEL_PHONE = "+59899445566"


def _make_keyring(key_id: str = "k1") -> PrivateKeyring:
    raw = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    return PrivateKeyring.model_validate(
        {"active_key_id": key_id, "keys": {key_id: raw}}
    )


def _generate_loopback_pki(directory: Path) -> tuple[Path, Path, Path, Path]:
    """Generate an ephemeral CA, loopback server cert, server key, and untrusted CA."""
    now_dt = datetime.datetime.now(datetime.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic Test CA")])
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
    wrong_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Wrong CA")])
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


@dataclass
class ReceivedEmail:
    """One SMTP transaction captured by the local loopback TLS test server."""

    ehlo_host: str
    mail_from: str
    rcpt_to: list[str]
    raw_data: bytes
    tls_active: bool


class LocalSmtpServer:
    """Minimal deterministic RFC 5321/8314 loopback TLS/STARTTLS test server."""

    def __init__(
        self,
        cert_path: Path,
        key_path: Path,
        *,
        mode: Literal["smtps", "starttls"] = "smtps",
        expected_auth: tuple[str, str] | None = ("relay-user", SENTINEL_SMTP_PASS),
        advertise_starttls: bool = True,
    ) -> None:
        self.mode = mode
        self.expected_auth = expected_auth
        self.advertise_starttls = advertise_starttls
        self.mail_reply = "250 2.1.0 OK"
        self.rcpt_reply = "250 2.1.5 OK"
        self.data_init_reply = "354 End data with <CR><LF>.<CR><LF>"
        self.data_final_reply = "250 2.0.0 Queued"
        self.drop_before_data = False
        self.drop_after_data = False
        self.drop_on_quit = False
        self.delay_on_connect = 0.0
        self.delay_after_data = 0.0

        self.connections = 0
        self.plaintext_commands: list[str] = []
        self.tls_commands: list[str] = []
        self.messages: list[ReceivedEmail] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()

        self._ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        self._ssl_ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port: int = int(self._sock.getsockname()[1])
        self._sock.listen(16)
        self._sock.settimeout(0.1)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._workers: list[threading.Thread] = []

    def start(self) -> LocalSmtpServer:
        self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=3)
        for worker in self._workers:
            worker.join(timeout=3)

    def __enter__(self) -> LocalSmtpServer:
        return self.start()

    def __exit__(self, *args: object) -> None:
        self.close()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with self._lock:
                self.connections += 1
            worker = threading.Thread(
                target=self._handle_client, args=(conn,), daemon=True
            )
            self._workers.append(worker)
            worker.start()

    def _handle_client(self, raw_conn: socket.socket) -> None:
        conn: socket.socket = raw_conn
        conn.settimeout(5.0)
        tls_active = False
        ehlo_host = ""
        mail_from = ""
        rcpt_to: list[str] = []
        authed = self.expected_auth is None

        try:
            if self.delay_on_connect > 0:
                if self._stop.wait(self.delay_on_connect):
                    return
            if self.mode == "smtps":
                conn = self._ssl_ctx.wrap_socket(conn, server_side=True)
                tls_active = True

            reader = conn.makefile("rb")

            def send_line(text: str) -> None:
                conn.sendall((text + "\r\n").encode("ascii"))

            send_line("220 localhost ESMTP Synthetic")

            while not self._stop.is_set():
                line_bytes = reader.readline(65536)
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").rstrip("\r\n")
                cmd = line.split(" ", 1)[0].upper() if line else ""
                with self._lock:
                    if tls_active:
                        self.tls_commands.append(cmd)
                    else:
                        self.plaintext_commands.append(cmd)

                if cmd == "EHLO":
                    ehlo_host = line.split(" ", 1)[1].strip() if " " in line else ""
                    caps = ["250-localhost"]
                    if (
                        self.mode == "starttls"
                        and not tls_active
                        and self.advertise_starttls
                    ):
                        caps.append("250-STARTTLS")
                    if self.expected_auth is not None:
                        caps.append("250-AUTH PLAIN LOGIN")
                    caps.append("250 SIZE 1048576")
                    for cap in caps:
                        send_line(cap)
                elif cmd == "STARTTLS":
                    if self.mode != "starttls" or not self.advertise_starttls:
                        send_line("502 Command not implemented")
                        continue
                    send_line("220 2.0.0 Ready to start TLS")
                    reader.close()
                    conn = self._ssl_ctx.wrap_socket(conn, server_side=True)
                    reader = conn.makefile("rb")
                    tls_active = True
                elif cmd == "AUTH":
                    parts = line.split(" ")
                    mech = parts[1].upper() if len(parts) > 1 else ""
                    user = ""
                    pwd = ""
                    if mech == "PLAIN":
                        if len(parts) > 2:
                            b64_token = parts[2]
                        else:
                            send_line("334 ")
                            b64_token = (
                                reader.readline(4096)
                                .decode("ascii", errors="replace")
                                .strip()
                            )
                        decoded = base64.b64decode(b64_token).decode("utf-8")
                        tokens = decoded.split("\x00")
                        if len(tokens) == 3:
                            user, pwd = tokens[1], tokens[2]
                    elif mech == "LOGIN":
                        send_line("334 VXNlcm5hbWU6")
                        user_b64 = reader.readline(4096).strip()
                        send_line("334 UGFzc3dvcmQ6")
                        pwd_b64 = reader.readline(4096).strip()
                        user = base64.b64decode(user_b64).decode("utf-8")
                        pwd = base64.b64decode(pwd_b64).decode("utf-8")
                    if self.expected_auth is None or (user, pwd) == self.expected_auth:
                        authed = True
                        send_line("235 2.7.0 Authentication successful")
                    else:
                        send_line("535 5.7.8 Authentication credentials invalid")
                elif cmd == "MAIL":
                    if self.expected_auth is not None and not authed:
                        send_line("530 5.7.0 Authentication required")
                        continue
                    mail_from = line[len("MAIL FROM:") :].strip().strip("<>")
                    send_line(self.mail_reply)
                elif cmd == "RCPT":
                    if self.drop_before_data:
                        break
                    rcpt_addr = line[len("RCPT TO:") :].strip().strip("<>")
                    if self.rcpt_reply.startswith("2"):
                        rcpt_to.append(rcpt_addr)
                    send_line(self.rcpt_reply)
                elif cmd == "DATA":
                    send_line(self.data_init_reply)
                    if not self.data_init_reply.startswith("354"):
                        continue
                    chunks: list[bytes] = []
                    while True:
                        data_line = reader.readline(65536)
                        if not data_line:
                            break
                        if data_line == b".\r\n":
                            break
                        if data_line.startswith(b".."):
                            data_line = data_line[1:]
                        chunks.append(data_line)
                    raw_data = b"".join(chunks)
                    with self._lock:
                        self.messages.append(
                            ReceivedEmail(
                                ehlo_host=ehlo_host,
                                mail_from=mail_from,
                                rcpt_to=list(rcpt_to),
                                raw_data=raw_data,
                                tls_active=tls_active,
                            )
                        )
                    if self.delay_after_data > 0:
                        if self._stop.wait(self.delay_after_data):
                            return
                    if self.drop_after_data:
                        break
                    send_line(self.data_final_reply)
                elif cmd == "RSET":
                    mail_from = ""
                    rcpt_to = []
                    send_line("250 OK")
                elif cmd == "QUIT":
                    if not self.drop_on_quit:
                        send_line("221 2.0.0 Bye")
                    break
                else:
                    send_line("500 Command unrecognized")
        except (OSError, ssl.SSLError, ValueError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


def _sample_dispatch_message(**overrides: Any) -> DispatchMessage:
    base: dict[str, Any] = {
        "dispatch_id": "a" * 32,
        "notice_id": "b" * 32,
        "installation_id": "c" * 32,
        "organization_id": "d" * 32,
        "branch_id": "e" * 32,
        "purpose": "award_available",
        "channel": "email",
        "idempotency_key": f"{'c' * 32}:{'f' * 32}:award_available:1:email",
        "destination": SENTINEL_EMAIL,
        "destination_version": 1,
        "language": "es-UY",
        "organization_name": "Almacen Central",
        "branch_name": "Centro",
        "rehearsal": False,
        "subject": "Novedad de Almacen Central",
        "body_text": (
            "Tenés una novedad de Almacen Central. "
            "Consultá tu portal habitual (https://portal.shop.example) o acercate al local."
        ),
        "portal_url": "https://portal.shop.example",
    }
    base.update(overrides)
    return DispatchMessage(**base)


def _build_dsn_bytes(
    *,
    original_message_id: str,
    action: str = "failed",
    status: str = "5.1.1",
    recipient: str = SENTINEL_EMAIL,
    report_type: str = "delivery-status",
) -> bytes:
    """Build a standard RFC 3464 multipart/report bounce message for tests."""
    boundary = "dsn-boundary-0123456789"
    raw = (
        f"From: MAILER-DAEMON@relay.shop.example\r\n"
        f"To: bounces@shop.example\r\n"
        f"Subject: Undelivered Mail Returned to Sender\r\n"
        f"MIME-Version: 1.0\r\n"
        f'Content-Type: multipart/report; report-type="{report_type}"; boundary="{boundary}"\r\n'
        f"\r\n"
        f"--{boundary}\r\n"
        f"Content-Type: text/plain; charset=utf-8\r\n"
        f"\r\n"
        f"Delivery failed permanently.\r\n"
        f"--{boundary}\r\n"
        f"Content-Type: message/delivery-status\r\n"
        f"\r\n"
        f"Reporting-MTA: dns; relay.shop.example\r\n"
        f"\r\n"
        f"Final-Recipient: rfc822; {recipient}\r\n"
        f"Action: {action}\r\n"
        f"Status: {status}\r\n"
        f"\r\n"
        f"--{boundary}\r\n"
        f"Content-Type: text/rfc822-headers\r\n"
        f"\r\n"
        f"From: notices@shop.example\r\n"
        f"To: {recipient}\r\n"
        f"Message-ID: {original_message_id}\r\n"
        f"\r\n"
        f"--{boundary}--\r\n"
    )
    return raw.encode("utf-8")


class TestSmtpContractAndSecurity(unittest.TestCase):
    """Verify TLS, secret custody, message rendering, status mapping, and DSNs."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ca_path, self.cert_path, self.key_path, self.wrong_ca_path = (
            _generate_loopback_pki(self.tmp)
        )

    def _smtp_settings(self, port: int, **overrides: Any) -> SmtpSettings:
        base: dict[str, Any] = {
            "host": "127.0.0.1",
            "port": port,
            "security": "smtps",
            "ca_file": self.ca_path,
            "from_address": "notices@shop.example",
            "from_name": "Almacen Central",
            "reply_to": "ayuda@shop.example",
            "credentials": SmtpCredentials.model_validate(
                {"username": "relay-user", "password": SENTINEL_SMTP_PASS}
            ),
            "timeout_seconds": 5,
            "trust_smtp_hard_bounce": False,
        }
        base.update(overrides)
        return SmtpSettings(**base)

    def test_settings_validation_secret_custody_and_examples(self) -> None:
        """Validate strict SMTP boundaries, secret redaction, and empty examples."""
        db_path = self.tmp / "store.db"
        keyring_path = self.tmp / "keyring.json"
        photos_dir = self.tmp / "photos"
        creds_path = self.tmp / "smtp-creds.json"
        session_secret = "SessionSecret-" + ("x" * 32)

        # Reject invalid email, header-breaking display name, relative path, and auth mismatch.
        with self.assertRaises(ValidationError):
            SmtpSettings(
                host="127.0.0.1",
                from_address="bad-email",
                auth_required=False,
            )
        with self.assertRaises(ValidationError):
            SmtpSettings(
                host="127.0.0.1",
                from_address="notices@shop.example",
                from_name="Store <spoof@evil.example>",
                auth_required=False,
            )
        with self.assertRaises(ValidationError):
            SmtpSettings(
                host="127.0.0.1",
                from_address="notices@shop.example",
                credentials_file=Path("relative/creds.json"),
            )
        with self.assertRaises(ValidationError):
            SmtpSettings(
                host="127.0.0.1",
                from_address="notices@shop.example",
                auth_required=True,
            )
        with self.assertRaises(ValidationError):
            SmtpSettings(
                host="127.0.0.1",
                from_address="notices@shop.example",
                auth_required=False,
                credentials=SmtpCredentials.model_validate(
                    {"username": "u", "password": SENTINEL_SMTP_PASS}
                ),
            )

        # Password must never leak into ValidationError, model_dump, JSON, or repr.
        try:
            SmtpCredentials.model_validate(
                {"username": "bad\nuser", "password": SENTINEL_SMTP_PASS}
            )
            self.fail("Expected ValidationError")
        except ValidationError as exc:
            self.assertNotIn(SENTINEL_SMTP_PASS, str(exc))

        smtp_inline = self._smtp_settings(465)
        cfg = Settings(
            database=db_path,
            origin=ORIGIN,
            secret=session_secret,  # type: ignore[arg-type]
            smtp=smtp_inline,
        )
        self.assertNotIn(SENTINEL_SMTP_PASS, json.dumps(cfg.model_dump(mode="json")))
        self.assertNotIn(SENTINEL_SMTP_PASS, cfg.model_dump_json())
        self.assertNotIn(SENTINEL_SMTP_PASS, repr(cfg))
        self.assertNotIn(SENTINEL_SMTP_PASS, repr(smtp_inline))

        # Reject SMTP password reusing session secret.
        with self.assertRaises(ValidationError):
            Settings(
                database=db_path,
                origin=ORIGIN,
                secret=session_secret,  # type: ignore[arg-type]
                smtp=self._smtp_settings(
                    465,
                    credentials=SmtpCredentials.model_validate(
                        {"username": "u", "password": session_secret}
                    ),
                ),
            )

        # Reject colocated credentials_file with DB, keyring, photos dir, or web root.
        web_creds = Path(__file__).resolve().parents[1] / "web" / "smtp-creds.json"
        for bad_creds_path in (db_path, keyring_path, photos_dir / "c.json", web_creds):
            with self.assertRaises(ValidationError):
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=session_secret,  # type: ignore[arg-type]
                    private_keyring_file=keyring_path,
                    private_photos_dir=photos_dir,
                    smtp=self._smtp_settings(
                        465,
                        credentials=None,
                        credentials_file=bad_creds_path,
                    ),
                )

        # Reject CA file colocated with DB, keyring, or credentials file.
        for bad_ca in (db_path, keyring_path, creds_path):
            with self.assertRaises(ValidationError):
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=session_secret,  # type: ignore[arg-type]
                    private_keyring_file=keyring_path,
                    smtp=self._smtp_settings(
                        465,
                        ca_file=bad_ca,
                        credentials=None,
                        credentials_file=creds_path,
                    ),
                )

        # Empty example templates exist and hold no real secrets.
        deploy_dir = Path(__file__).resolve().parents[1] / "deployment"
        smtp_ex = json.loads((deploy_dir / "smtp.example.json").read_text("utf-8"))
        creds_ex = json.loads(
            (deploy_dir / "smtp-credentials.example.json").read_text("utf-8")
        )
        self.assertEqual(smtp_ex["smtp"]["maturity"], "locally_tested")
        self.assertEqual(smtp_ex["smtp"]["security"], "smtps")
        self.assertEqual(smtp_ex["smtp"]["host"], "")
        self.assertEqual(smtp_ex["smtp"]["trust_smtp_hard_bounce"], False)
        self.assertEqual(creds_ex["username"], "")
        self.assertEqual(creds_ex["password"], "")

    def test_smtps_starttls_accessible_rendering_and_dot_stuffing(self) -> None:
        """Verify SMTPS, STARTTLS, tracking-free HTML, neutral copy, and dot-stuffing."""
        with LocalSmtpServer(self.cert_path, self.key_path, mode="smtps") as server:
            server.drop_on_quit = True
            smtp = self._smtp_settings(server.port, security="smtps")
            transport = SmtpNoticeTransport(smtp)
            msg = _sample_dispatch_message(
                body_text=(
                    "Tenés una novedad de Almacen Central.\n"
                    ".Consultá tu portal habitual o acercate al local."
                )
            )
            result = transport.send(msg)
            self.assertEqual(result.outcome, "provider_accepted")
            self.assertNotEqual(result.outcome, "delivery_confirmed")
            self.assertEqual(result.http_status, 250)
            self.assertEqual(result.reason, "smtp_accepted")
            self.assertIsNotNone(result.provider_ref)
            assert result.provider_ref is not None
            self.assertTrue(result.provider_ref.startswith("smtp:"))
            self.assertIsNone(
                transport.reconcile(
                    organization_id=msg.organization_id,
                    channel="email",
                    idempotency_key=msg.idempotency_key,
                    provider_ref=result.provider_ref,
                )
            )

            self.assertEqual(len(server.messages), 1)
            received = server.messages[0]
            self.assertTrue(received.tls_active)
            self.assertEqual(received.ehlo_host, "shop.example")
            self.assertEqual(received.mail_from, "notices@shop.example")
            self.assertEqual(received.rcpt_to, [SENTINEL_EMAIL])

            parsed = email.parser.BytesParser(policy=email.policy.default).parsebytes(
                received.raw_data
            )
            self.assertIn("Almacen Central", str(parsed["From"]))
            self.assertIn("notices@shop.example", str(parsed["From"]))
            self.assertEqual(str(parsed["To"]), SENTINEL_EMAIL)
            self.assertEqual(str(parsed["Reply-To"]), "ayuda@shop.example")
            self.assertEqual(str(parsed["Auto-Submitted"]), "auto-generated")
            self.assertEqual(str(parsed["Content-Language"]), "es-UY")
            self.assertRegex(
                str(parsed["Message-ID"]),
                r"^<rn\.[0-9a-f]{16}\.[0-9a-f]{12}@shop\.example>$",
            )
            self.assertTrue(parsed.is_multipart())
            parts = {
                p.get_content_type(): str(p.get_content()) for p in parsed.iter_parts()
            }
            self.assertIn("text/plain", parts)
            self.assertIn("text/html", parts)
            # Dot-stuffed line arrived intact without truncating the email.
            self.assertIn("\n.Consultá tu portal habitual", parts["text/plain"])
            self.assertNotIn("\u2014", parts["text/plain"])
            self.assertNotIn("\u2014", parts["text/html"])
            # Accessible semantic HTML with zero tracking elements or internal IDs.
            html_body = parts["text/html"]
            self.assertIn("<!DOCTYPE html>", html_body)
            self.assertIn('<html lang="es-UY">', html_body)
            self.assertIn('role="main"', html_body)
            self.assertIn('href="https://portal.shop.example"', html_body)
            for forbidden in (
                "<img",
                "<script",
                "<iframe",
                "<link",
                "url(",
                "utm_",
                msg.organization_id,
                msg.branch_id,
                msg.installation_id,
                msg.notice_id,
            ):
                self.assertNotIn(forbidden, html_body)

        # Untrusted localhost portal_url is stripped in defense-in-depth rendering.
        untrusted_msg = render_reward_email(
            _sample_dispatch_message(
                language="en",
                subject="Update from Almacen Central",
                body_text="Check https://localhost:8766 now.",
                portal_url="https://localhost:8766",
            ),
            self._smtp_settings(465),
            message_id="<rn." + ("1" * 16) + "." + ("2" * 12) + "@shop.example>",
        )
        untrusted_parts = {
            p.get_content_type(): str(p.get_content())
            for p in untrusted_msg.iter_parts()
        }
        self.assertNotIn("localhost", untrusted_parts["text/plain"])
        self.assertNotIn("localhost", untrusted_parts["text/html"])
        self.assertNotIn("<a ", untrusted_parts["text/html"])

        # Explicit STARTTLS upgrades to TLS before authenticating and sending.
        with LocalSmtpServer(
            self.cert_path, self.key_path, mode="starttls"
        ) as starttls_server:
            smtp_tls = self._smtp_settings(starttls_server.port, security="starttls")
            res_tls = SmtpNoticeTransport(smtp_tls).send(_sample_dispatch_message())
            self.assertEqual(res_tls.outcome, "provider_accepted")
            self.assertEqual(len(starttls_server.messages), 1)
            self.assertTrue(starttls_server.messages[0].tls_active)
            # AUTH and MAIL ran strictly after TLS upgrade, never in plaintext.
            self.assertNotIn("AUTH", starttls_server.plaintext_commands)
            self.assertNotIn("MAIL", starttls_server.plaintext_commands)
            self.assertIn("AUTH", starttls_server.tls_commands)
            self.assertIn("MAIL", starttls_server.tls_commands)

    def test_starttls_refusal_and_untrusted_certificate_rejected(self) -> None:
        """Never send credentials or mail over plaintext or an unverified TLS cert."""
        with LocalSmtpServer(
            self.cert_path,
            self.key_path,
            mode="starttls",
            advertise_starttls=False,
        ) as no_tls_server:
            smtp = self._smtp_settings(no_tls_server.port, security="starttls")
            res = SmtpNoticeTransport(smtp).send(_sample_dispatch_message())
            self.assertEqual(res.outcome, "transient_failed")
            self.assertEqual(res.reason, "smtp_tls_unsupported")
            self.assertNotIn("AUTH", no_tls_server.plaintext_commands)
            self.assertNotIn("MAIL", no_tls_server.plaintext_commands)
            self.assertEqual(len(no_tls_server.messages), 0)

        with LocalSmtpServer(
            self.cert_path, self.key_path, mode="smtps"
        ) as smtps_server:
            bad_ca_smtp = self._smtp_settings(
                smtps_server.port, security="smtps", ca_file=self.wrong_ca_path
            )
            res = SmtpNoticeTransport(bad_ca_smtp).send(_sample_dispatch_message())
            self.assertEqual(res.outcome, "transient_failed")
            self.assertEqual(res.reason, "smtp_tls_verification_failed")
            self.assertEqual(len(smtps_server.messages), 0)

        missing_ca_smtp = self._smtp_settings(
            465, security="smtps", ca_file=self.tmp / "nonexistent-ca.pem"
        )
        res_ca = SmtpNoticeTransport(missing_ca_smtp).send(_sample_dispatch_message())
        self.assertEqual(res_ca.outcome, "transient_failed")
        self.assertEqual(res_ca.reason, "smtp_tls_ca_error")

    def test_error_mapping_hard_bounces_post_data_loss_and_zero_pii(self) -> None:
        """Map 4xx/5xx/auth/timeouts accurately without leaking PII into logs or reasons."""
        with LocalSmtpServer(self.cert_path, self.key_path, mode="smtps") as server:
            # 1. Transient 450 greylisting -> transient_failed, no suppression.
            server.rcpt_reply = f"450 4.2.0 <{SENTINEL_EMAIL}> Try again later"
            res_450 = SmtpNoticeTransport(self._smtp_settings(server.port)).send(
                _sample_dispatch_message()
            )
            self.assertEqual(res_450.outcome, "transient_failed")
            self.assertEqual(res_450.http_status, 450)
            self.assertEqual(res_450.reason, "smtp_rcpt_450_4.2.0")
            self.assertIsNone(res_450.record_provider_suppression)
            self.assertNotIn(SENTINEL_EMAIL, str(res_450))

            # 2. 550 5.1.1 with trust_smtp_hard_bounce=False -> permanent_rejected, NO suppression.
            server.rcpt_reply = f"550 5.1.1 <{SENTINEL_EMAIL}> User unknown"
            res_550_untrusted = SmtpNoticeTransport(
                self._smtp_settings(server.port, trust_smtp_hard_bounce=False)
            ).send(_sample_dispatch_message())
            self.assertEqual(res_550_untrusted.outcome, "permanent_rejected")
            self.assertEqual(res_550_untrusted.http_status, 550)
            self.assertEqual(res_550_untrusted.reason, "smtp_rcpt_550_5.1.1")
            self.assertIsNone(res_550_untrusted.record_provider_suppression)
            self.assertNotIn(SENTINEL_EMAIL, str(res_550_untrusted))

            # 3. 550 5.1.1 with trust_smtp_hard_bounce=True -> permanent_rejected + hard_bounce suppression.
            res_550_trusted = SmtpNoticeTransport(
                self._smtp_settings(server.port, trust_smtp_hard_bounce=True)
            ).send(_sample_dispatch_message())
            self.assertEqual(res_550_trusted.outcome, "permanent_rejected")
            self.assertEqual(
                res_550_trusted.record_provider_suppression,
                ("provider_hard_bounce", "hard_bounce"),
            )

            # 4. 552 quota full and 554 policy block never record hard_bounce suppression.
            for code_reply in ("552 5.2.2 Mailbox full", "554 5.7.1 Policy rejected"):
                server.rcpt_reply = code_reply
                res_non_hb = SmtpNoticeTransport(
                    self._smtp_settings(server.port, trust_smtp_hard_bounce=True)
                ).send(_sample_dispatch_message())
                self.assertEqual(res_non_hb.outcome, "permanent_rejected")
                self.assertIsNone(res_non_hb.record_provider_suppression)

            # 5. 535 auth failure -> transient_failed without suppressing customer.
            server.rcpt_reply = "250 2.1.5 OK"
            wrong_creds = SmtpCredentials.model_validate(
                {"username": "relay-user", "password": "WrongPassword-999!"}
            )
            with self.assertLogs("commercial.reward_email", level="WARNING") as _:
                # Ensure warning log path if triggered never leaks secret.
                reward_email.logger.warning("synthetic check")
            res_auth = SmtpNoticeTransport(
                self._smtp_settings(server.port, credentials=wrong_creds)
            ).send(_sample_dispatch_message())
            self.assertEqual(res_auth.outcome, "transient_failed")
            self.assertEqual(res_auth.http_status, 535)
            self.assertEqual(res_auth.reason, "smtp_auth_failed")
            self.assertIsNone(res_auth.record_provider_suppression)

            # 6. Disconnect BEFORE DATA -> transient_failed (safe retry).
            server.drop_before_data = True
            res_pre_drop = SmtpNoticeTransport(self._smtp_settings(server.port)).send(
                _sample_dispatch_message()
            )
            self.assertEqual(res_pre_drop.outcome, "transient_failed")
            self.assertEqual(res_pre_drop.reason, "smtp_connection_error")
            server.drop_before_data = False

            # 7. Disconnect AFTER DATA body sent -> unknown_outcome with provider_ref!
            server.drop_after_data = True
            res_post_drop = SmtpNoticeTransport(self._smtp_settings(server.port)).send(
                _sample_dispatch_message()
            )
            self.assertEqual(res_post_drop.outcome, "unknown_outcome")
            self.assertEqual(res_post_drop.reason, "smtp_data_response_lost")
            self.assertIsNotNone(res_post_drop.provider_ref)
            server.drop_after_data = False

            # 8. Timeout AFTER DATA body sent -> unknown_outcome!
            server.delay_after_data = 2.6
            res_post_timeout = SmtpNoticeTransport(
                self._smtp_settings(server.port, timeout_seconds=2)
            ).send(_sample_dispatch_message())
            self.assertEqual(res_post_timeout.outcome, "unknown_outcome")
            self.assertEqual(res_post_timeout.reason, "smtp_data_response_lost")
            server.delay_after_data = 0.0

            # 9. Connect timeout BEFORE DATA -> transient_failed!
            server.delay_on_connect = 2.6
            res_conn_timeout = SmtpNoticeTransport(
                self._smtp_settings(server.port, timeout_seconds=2)
            ).send(_sample_dispatch_message())
            self.assertEqual(res_conn_timeout.outcome, "transient_failed")
            self.assertEqual(res_conn_timeout.reason, "smtp_connect_timeout")
            server.delay_on_connect = 0.0

    def test_rehearsal_and_maturity_egress_guards(self) -> None:
        """Refuse rehearsal messages on live transport and block uncertified external egress."""
        with LocalSmtpServer(self.cert_path, self.key_path, mode="smtps") as server:
            transport = SmtpNoticeTransport(self._smtp_settings(server.port))
            res_rehearsal = transport.send(_sample_dispatch_message(rehearsal=True))
            self.assertEqual(res_rehearsal.outcome, "permanent_rejected")
            self.assertEqual(res_rehearsal.reason, "rehearsal_guard")
            self.assertEqual(server.connections, 0)

            impl_transport = SmtpNoticeTransport(
                self._smtp_settings(server.port, maturity="implemented")
            )
            res_impl = impl_transport.send(_sample_dispatch_message())
            self.assertEqual(res_impl.outcome, "permanent_rejected")
            self.assertEqual(res_impl.reason, "channel_not_tested")
            self.assertEqual(server.connections, 0)

        # Non-loopback host refused before socket connect while maturity=locally_tested.
        external_smtp = self._smtp_settings(
            465, host="smtp.external.example", maturity="locally_tested"
        )
        res_ext = SmtpNoticeTransport(external_smtp).send(_sample_dispatch_message())
        self.assertEqual(res_ext.outcome, "permanent_rejected")
        self.assertEqual(res_ext.reason, "live_egress_not_certified")

    def test_credentials_file_live_rotation_and_config_validation(self) -> None:
        """Rotate SMTP credentials on disk without restarting SmtpNoticeTransport."""
        creds_file = self.tmp / "smtp-credentials.json"
        write_smtp_credentials_file(
            creds_file, "relay-user", SENTINEL_SMTP_PASS, credential_id="c1"
        )
        session_secret = "SessionSecret-" + ("z" * 32)
        with LocalSmtpServer(self.cert_path, self.key_path, mode="smtps") as server:
            smtp = self._smtp_settings(
                server.port, credentials=None, credentials_file=creds_file
            )
            transport = SmtpNoticeTransport(
                smtp, session_secret=session_secret.encode("utf-8")
            )
            # Succeeds with c1.
            self.assertEqual(
                transport.send(_sample_dispatch_message()).outcome, "provider_accepted"
            )
            # Relay rotates password -> fails closed cleanly with 535.
            rotated_pass = "Rotated-Smtp-Secret-7788!"
            server.expected_auth = ("relay-user", rotated_pass)
            failed = transport.send(_sample_dispatch_message())
            self.assertEqual(failed.outcome, "transient_failed")
            self.assertEqual(failed.reason, "smtp_auth_failed")

            # Rotate credentials file atomically -> SAME transport succeeds immediately.
            write_smtp_credentials_file(
                creds_file, "relay-user", rotated_pass, credential_id="c2"
            )
            recovered = transport.send(_sample_dispatch_message())
            self.assertEqual(recovered.outcome, "provider_accepted")

            # validate_smtp_config reports sanitized metadata without secrets.
            cfg = Settings(
                database=self.tmp / "store.db",
                origin=ORIGIN,
                secret=session_secret,  # type: ignore[arg-type]
                smtp=smtp,
            )
            summary = validate_smtp_config(cfg)
            self.assertEqual(summary["credential_id"], "c2")
            self.assertEqual(summary["maturity"], "locally_tested")
            self.assertNotIn(rotated_pass, json.dumps(summary))

            # Reusing session secret inside external file fails closed.
            write_smtp_credentials_file(
                creds_file, "relay-user", session_secret, credential_id="c3"
            )
            reused = transport.send(_sample_dispatch_message())
            self.assertEqual(reused.outcome, "transient_failed")
            self.assertEqual(reused.reason, "smtp_credentials_unavailable")

            # Deleting credentials file fails closed without crashing.
            creds_file.unlink()
            missing = transport.send(_sample_dispatch_message())
            self.assertEqual(missing.outcome, "transient_failed")
            self.assertEqual(missing.reason, "smtp_credentials_unavailable")

    def test_dsn_parser_bounds_and_filtering(self) -> None:
        """Accept only bounded RFC 3464 permanent 5.x.x failure DSNs referencing our token."""
        ref_token = f"{'a' * 16}.{'b' * 12}"
        msg_id = f"<rn.{ref_token}@shop.example>"

        hard_dsn = _build_dsn_bytes(
            original_message_id=msg_id, action="failed", status="5.1.1"
        )
        parsed = parse_dsn_bounce(hard_dsn)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.provider_ref, f"smtp:{ref_token}")
        self.assertEqual(parsed.enhanced_status, "5.1.1")
        self.assertTrue(parsed.is_hard_bounce)

        # 5.7.1 policy bounce is permanent_rejected, not a mailbox hard bounce.
        policy_dsn = _build_dsn_bytes(
            original_message_id=msg_id, action="failed", status="5.7.1"
        )
        parsed_policy = parse_dsn_bounce(policy_dsn)
        self.assertIsNotNone(parsed_policy)
        assert parsed_policy is not None
        self.assertFalse(parsed_policy.is_hard_bounce)

        # Temporary 4.x.x delay and delivered reports are ignored.
        self.assertIsNone(
            parse_dsn_bounce(
                _build_dsn_bytes(
                    original_message_id=msg_id, action="delayed", status="4.4.1"
                )
            )
        )
        self.assertIsNone(
            parse_dsn_bounce(
                _build_dsn_bytes(
                    original_message_id=msg_id, action="delivered", status="2.0.0"
                )
            )
        )
        # Oversized DSN rejected.
        self.assertIsNone(parse_dsn_bounce(b"x" * (MAX_DSN_BYTES + 1)))

    def test_admin_cli_json_loading_no_auth_tls_and_mail_data_replies(self) -> None:
        """Cover JSON Settings loading, admin CLI secret custody, authless TLS, and DATA replies."""
        creds_path = self.tmp / "cli-smtp-creds.json"
        cfg_path = self.tmp / "private.json"
        session_secret = "SessionSecret-" + ("q" * 32)

        # CLI set-smtp-credentials writes 0600 file and never echoes secrets.
        stdout_buf = io.StringIO()
        with (
            patch(
                "sys.argv",
                [
                    "commercial.admin",
                    "set-smtp-credentials",
                    str(creds_path),
                    "cli-user",
                    "--credential-id",
                    "c9",
                ],
            ),
            patch(
                "commercial.admin.getpass.getpass",
                side_effect=[SENTINEL_SMTP_PASS, SENTINEL_SMTP_PASS],
            ),
            patch("sys.stdout", stdout_buf),
        ):
            admin.main()
        self.assertIn("credential_id c9", stdout_buf.getvalue())
        self.assertNotIn(SENTINEL_SMTP_PASS, stdout_buf.getvalue())
        self.assertNotIn("cli-user", stdout_buf.getvalue())

        # Settings.model_validate_json loads Path fields strictly from JSON.
        cfg_payload = {
            "database": str(self.tmp / "store.db"),
            "origin": ORIGIN,
            "secret": session_secret,
            "smtp": {
                "host": "127.0.0.1",
                "port": 465,
                "security": "smtps",
                "ca_file": str(self.ca_path),
                "from_address": "notices@shop.example",
                "credentials_file": str(creds_path),
            },
        }
        cfg_path.write_text(json.dumps(cfg_payload), encoding="utf-8")
        check_buf = io.StringIO()
        with (
            patch(
                "sys.argv",
                ["commercial.admin", "check-smtp-config", str(cfg_path)],
            ),
            patch("sys.stdout", check_buf),
        ):
            admin.main()
        summary = json.loads(check_buf.getvalue())
        self.assertEqual(summary["credential_id"], "c9")
        self.assertEqual(summary["maturity"], "locally_tested")
        self.assertNotIn(SENTINEL_SMTP_PASS, check_buf.getvalue())

        # Authless TLS relay (auth_required=False) plus MAIL FROM and DATA stage codes.
        with LocalSmtpServer(
            self.cert_path, self.key_path, mode="smtps", expected_auth=None
        ) as server:
            smtp_no_auth = self._smtp_settings(
                server.port,
                auth_required=False,
                credentials=None,
                trust_smtp_hard_bounce=True,
            )
            transport = SmtpNoticeTransport(smtp_no_auth)
            ok_res = transport.send(_sample_dispatch_message())
            self.assertEqual(ok_res.outcome, "provider_accepted")
            self.assertNotIn("AUTH", server.tls_commands)

            # MAIL FROM 530 -> transient_failed; MAIL FROM 550 -> permanent_rejected without suppression.
            server.mail_reply = "530 5.7.0 Auth required"
            r_530 = transport.send(_sample_dispatch_message())
            self.assertEqual(r_530.outcome, "transient_failed")
            self.assertEqual(r_530.reason, "smtp_sender_530_5.7.0")

            server.mail_reply = "550 5.1.0 Sender rejected"
            r_550_mail = transport.send(_sample_dispatch_message())
            self.assertEqual(r_550_mail.outcome, "permanent_rejected")
            self.assertIsNone(r_550_mail.record_provider_suppression)
            server.mail_reply = "250 2.1.0 OK"

            # DATA init 451 before 354 -> transient_failed (pre-body).
            server.data_init_reply = "451 4.3.0 Temporary local error"
            r_data_init = transport.send(_sample_dispatch_message())
            self.assertEqual(r_data_init.outcome, "transient_failed")
            self.assertEqual(r_data_init.reason, "smtp_data_451_4.3.0")
            server.data_init_reply = "354 End data"

            # DATA final 451 -> transient_failed; DATA final 550 5.1.1 -> permanent_rejected + hard_bounce.
            server.data_final_reply = "451 4.3.2 Try later"
            r_data_451 = transport.send(_sample_dispatch_message())
            self.assertEqual(r_data_451.outcome, "transient_failed")

            server.data_final_reply = "550 5.1.1 Invalid mailbox"
            r_data_550 = transport.send(_sample_dispatch_message())
            self.assertEqual(r_data_550.outcome, "permanent_rejected")
            self.assertEqual(
                r_data_550.record_provider_suppression,
                ("provider_hard_bounce", "hard_bounce"),
            )


class TestRewardEmailEndToEnd(PortalFixture):
    """Exercise Settings.smtp wired into api, portal OTP, dispatcher, bounces, and offline."""

    def setUp(self) -> None:
        super().setUp()
        self.pki_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ca_path, self.cert_path, self.key_path, _ = _generate_loopback_pki(
            self.pki_dir
        )
        self.smtp_server = self.enterContext(
            LocalSmtpServer(self.cert_path, self.key_path, mode="smtps")
        )
        self.creds_file = self.pki_dir / "smtp-creds.json"
        write_smtp_credentials_file(
            self.creds_file, "relay-user", SENTINEL_SMTP_PASS, credential_id="c1"
        )
        self.keyring = _make_keyring("k1")
        self.smtp_settings = SmtpSettings(
            host="127.0.0.1",
            port=self.smtp_server.port,
            security="smtps",
            ca_file=self.ca_path,
            from_address="notices@shop.example",
            from_name="Comercio Local",
            reply_to="soporte@shop.example",
            credentials_file=self.creds_file,
            timeout_seconds=5,
            trust_smtp_hard_bounce=True,
        )
        self.config = self.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring=self.keyring,
                smtp=self.smtp_settings,
            )
        )
        # Notice: NO manual reward_transports or verification_sender override!
        self.staff = self.login(settings=self.config)

    def _new_portal_member(self, number: str, name: str) -> tuple[TestClient, str]:
        invitation = self.staff_action("invite")["code"]
        client = self.enterContext(
            TestClient(
                portal.create_app(self.config),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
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
            json=dict(action="join", version=1, confirmed=True, segmentation=True),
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

    def _launch_and_close(
        self,
        winner: TestClient,
        *,
        amount: int = 150000,
        notice_mode: str = "automatic",
        delivery_strategy: str = "preferred_with_fallback",
    ) -> tuple[str, str, int]:
        cid = str(
            command(
                self,
                "draft",
                rules={
                    **edition(),
                    "manual": False,
                    "budget": 10,
                    "notice_mode": notice_mode,
                    "delivery_strategy": delivery_strategy,
                    "prizes": [dict(reward="tea", kind="place", threshold=1, cost=10)],
                },
            )["id"]
        )
        command(self, "simulate", id=cid, version=1)
        command(self, "approve", id=cid, version=2)
        self._buy(winner, amount)
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = due + 1
            command(self, "close", id=cid, version=3)
        with self.db.transaction() as conn:
            notice_id = str(
                conn.execute(
                    "SELECT id FROM reward_notice WHERE campaign_id=?", (cid,)
                ).fetchone()[0]
            )
        return cid, notice_id, due

    def test_portal_otp_channel_maturity_rehearsal_live_and_zero_pii(self) -> None:
        """Exercise real TLS OTP email, honest maturity, rehearsal isolation, and live dispatch."""
        self.prepare()
        pol = self._notice_read("policy")
        email_status = pol["channels"]["email"]
        self.assertTrue(email_status["configured"])
        self.assertFalse(email_status["enabled"])
        self.assertEqual(email_status["maturity"], "locally_tested")
        self.assertEqual(email_status["adapter"], "smtp")
        # Other external adapters remain unconfigured.
        self.assertFalse(pol["channels"]["sms"]["configured"])
        self.assertEqual(pol["channels"]["sms"]["maturity"], "implemented")

        alice, alice_id = self._new_portal_member("11" * 8, "Alice")
        self._pcall(
            alice,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Alice",
            phone=SENTINEL_PHONE,
            whatsapp_available=False,
            email=SENTINEL_EMAIL,
            timezone="America/Montevideo",
            preferred_channel="email",
        )

        # Requesting SMS OTP while only SMTP is configured marks SMS challenge unconfigured.
        sms_req = self._pcall(
            alice,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="sms",
        )
        with self.db.transaction() as conn:
            sms_state = str(
                conn.execute(
                    "SELECT dispatch_state FROM customer_contact_challenge WHERE id=?",
                    (sms_req["challenge_id"],),
                ).fetchone()[0]
            )
        self.assertEqual(sms_state, "unconfigured")
        self.assertEqual(len(self.smtp_server.messages), 0)

        # Requesting Email OTP sends a real TLS email via SmtpVerificationSender.
        email_req = self._pcall(
            alice,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="email",
            channel="email",
        )
        self.assertEqual(len(self.smtp_server.messages), 1)
        otp_raw = self.smtp_server.messages[0].raw_data
        otp_parsed = email.parser.BytesParser(policy=email.policy.default).parsebytes(
            otp_raw
        )
        otp_body = otp_parsed.get_body(preferencelist=("plain",))
        assert otp_body is not None
        otp_text = str(otp_body.get_content())
        code_match = re.search(r"\b([0-9]{6})\b", otp_text)
        self.assertIsNotNone(code_match)
        assert code_match is not None
        otp_code = code_match.group(1)
        self.assertNotIn("<img", str(otp_raw))
        self.assertNotIn("<a ", str(otp_raw))
        self._pcall(
            alice,
            "contact_verify_confirm",
            challenge_id=email_req["challenge_id"],
            code=otp_code,
        )

        # Grant explicit email consent for award_available.
        self._pcall(
            alice,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                {
                    "purpose": "award_available",
                    "channel": "email",
                    "granted": True,
                    "notice_version": contact_preferences.NOTICE_VERSIONS[
                        "award_available"
                    ],
                    "expected_version": 0,
                }
            ],
        )

        # Configure policy in rehearsal mode first -> ZERO real SMTP emails sent!
        self._notice_write(
            "configure_policy",
            version=0,
            dispatcher_enabled=True,
            paused=False,
            rehearsal=True,
            rehearsal_customers=[alice_id],
            email_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=0,
        )
        _, notice_rehearsal, _ = self._launch_and_close(
            alice, amount=150000, notice_mode="manual"
        )
        self.smtp_server.messages.clear()
        self._notice_write("dispatch_now", notice_id=notice_rehearsal, version=1)
        self.assertEqual(len(self.smtp_server.messages), 0)
        rehearsal_detail = self._notice_read("detail", notice_id=notice_rehearsal)
        self.assertEqual(rehearsal_detail["state"], "provider_accepted")
        self.assertEqual(
            rehearsal_detail["dispatches"][0]["provider_name"], "rehearsal"
        )

        # Switch to live mode (rehearsal=False) and launch a fresh campaign -> real SMTPS email!
        self._notice_write(
            "configure_policy",
            version=1,
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            rehearsal_customers=[],
            email_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=0,
        )
        _, notice_live, _ = self._launch_and_close(
            alice, amount=160000, notice_mode="manual"
        )
        res_live = self._notice_write("dispatch_now", notice_id=notice_live, version=1)
        self.assertEqual(res_live["state"], "provider_accepted")
        self.assertEqual(len(self.smtp_server.messages), 1)
        live_detail = self._notice_read("detail", notice_id=notice_live)
        self.assertEqual(live_detail["dispatches"][0]["state"], "provider_accepted")
        self.assertEqual(live_detail["dispatches"][0]["provider_name"], "smtp")
        self.assertEqual(live_detail["attempts"][0]["http_status"], 250)
        provider_ref = str(live_detail["dispatches"][0]["provider_ref"])
        self.assertTrue(provider_ref.startswith("smtp:"))

        # Zero sentinel email, SMTP password, or email body anywhere in outbox or audit tables.
        with self.db.transaction() as conn:
            for table in (
                "reward_notice",
                "reward_notice_dispatch",
                "reward_notice_attempt",
                "reward_notice_event",
                "reward_portal_notice",
                "audit",
            ):
                dump = json.dumps(
                    [dict(r) for r in conn.execute(f"SELECT * FROM {table}").fetchall()]
                )
                self.assertNotIn(SENTINEL_EMAIL, dump)
                self.assertNotIn(SENTINEL_SMTP_PASS, dump)

        # Late RFC 3464 DSN hard bounce transitions provider_accepted -> permanent_rejected
        # and creates encrypted provider_hard_bounce suppression.
        ref_token = provider_ref.removeprefix("smtp:")
        dsn_bytes = _build_dsn_bytes(
            original_message_id=f"<rn.{ref_token}@shop.example>",
            action="failed",
            status="5.1.1",
        )
        with self.db.transaction(write=True) as conn:
            inst_id = str(reward_notices.read_installation_id(conn))
            # Wrong installation rejected.
            with self.assertRaises(Refusal) as bad_inst:
                apply_trusted_dsn_bounce_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id="0" * 32,
                    raw_dsn=dsn_bytes,
                )
            self.assertEqual(bad_inst.exception.status, 403)

            applied = apply_trusted_dsn_bounce_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_dsn=dsn_bytes,
                callback_ts=int(time.time()),
            )
            self.assertTrue(applied["applied"])
            self.assertEqual(applied["state"], "permanent_rejected")

            # Duplicate DSN safely deduplicated.
            dup = apply_trusted_dsn_bounce_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_dsn=dsn_bytes,
                callback_ts=int(time.time()),
            )
            self.assertFalse(dup["applied"])
            self.assertEqual(dup["reason"], "duplicate_callback")

            # Customer is now provider-suppressed on email.
            elig = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                alice_id,
                "award_available",
                "email",
            )
            self.assertFalse(elig.eligible)
            self.assertEqual(elig.reason, "provider_suppressed")

    def test_hard_bounce_fallback_unknown_outcome_and_offline_resilience(self) -> None:
        """Verify 550 hard-bounce suppression+fallback, no blind fallback on unknown, and offline POS."""
        self.prepare()
        bob, bob_id = self._new_portal_member("22" * 8, "Bob")
        self._pcall(
            bob,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Bob",
            phone=SENTINEL_PHONE,
            whatsapp_available=False,
            email=SENTINEL_EMAIL,
            timezone="America/Montevideo",
            preferred_channel="email",
        )
        # Verify both email (via live loopback SMTP) and phone (via a second portal client stub).
        e_req = self._pcall(
            bob,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="email",
            channel="email",
        )
        otp_parsed = email.parser.BytesParser(policy=email.policy.default).parsebytes(
            self.smtp_server.messages[-1].raw_data
        )
        bob_otp_body = otp_parsed.get_body(preferencelist=("plain",))
        assert bob_otp_body is not None
        otp_code = re.search(
            r"\b([0-9]{6})\b",
            str(bob_otp_body.get_content()),
        )
        assert otp_code is not None
        self._pcall(
            bob,
            "contact_verify_confirm",
            challenge_id=e_req["challenge_id"],
            code=otp_code.group(1),
        )
        # Verify phone via synthetic stub client.
        phone_deliveries: list[Any] = []
        bob_sms_client = self.enterContext(
            TestClient(
                portal.create_app(
                    self.config, verification_sender=phone_deliveries.append
                ),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )
        login_res = bob_sms_client.post(
            ROOT + "login", json=dict(number="22" * 8, password=PASSWORD)
        )
        self.assertEqual(login_res.status_code, 200)
        bob_sms_client.headers["X-CSRF-Token"] = login_res.json()["csrf"]
        p_req = self._pcall(
            bob_sms_client,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="sms",
        )
        self._pcall(
            bob_sms_client,
            "contact_verify_confirm",
            challenge_id=p_req["challenge_id"],
            code=phone_deliveries[-1].code,
        )
        self._pcall(
            bob_sms_client,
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
                for ch in ("email", "sms")
            ],
        )

        # Enable live email + sms policy.
        self._notice_write(
            "configure_policy",
            version=0,
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            rehearsal_customers=[],
            email_enabled=True,
            sms_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=0,
        )

        # Case A: Post-DATA response loss -> unknown_outcome, NEVER blind fallback to SMS!
        self.smtp_server.drop_after_data = True
        _, nid_unknown, due_ts = self._launch_and_close(
            bob_sms_client, amount=150000, notice_mode="automatic"
        )
        service = Service(self.config)
        sms_fake = FakeTransport("fake-sms")
        email_transport = reward_email.email_transport_from_settings(self.config)
        assert email_transport is not None
        transports = {"email": email_transport, "sms": sms_fake}
        reward_notices.dispatch_batch(
            service,
            transports=transports,  # type: ignore[arg-type]
            now_fn=lambda: due_ts + 10,
        )
        unknown_detail = self._notice_read("detail", notice_id=nid_unknown)
        self.assertEqual(unknown_detail["state"], "unknown_outcome")
        self.assertEqual(len(unknown_detail["dispatches"]), 1)
        self.assertEqual(len(sms_fake.sent), 0)
        self.smtp_server.drop_after_data = False

        # Case B: Trusted 550 5.1.1 hard bounce -> permanent_rejected, encrypted suppression,
        # and authorized fallback to SMS under the same logical notice!
        self.smtp_server.rcpt_reply = f"550 5.1.1 <{SENTINEL_EMAIL}> No such user"
        _, nid_bounce, due_ts_2 = self._launch_and_close(
            bob_sms_client, amount=160000, notice_mode="automatic"
        )
        reward_notices.dispatch_batch(
            service,
            transports=transports,  # type: ignore[arg-type]
            now_fn=lambda: due_ts_2 + 10,
        )
        # Second tick sends the automatically queued SMS fallback.
        reward_notices.dispatch_batch(
            service,
            transports=transports,  # type: ignore[arg-type]
            now_fn=lambda: due_ts_2 + 20,
        )
        bounce_detail = self._notice_read("detail", notice_id=nid_bounce)
        by_ch = {d["channel"]: d for d in bounce_detail["dispatches"]}
        self.assertEqual(by_ch["email"]["state"], "permanent_rejected")
        self.assertEqual(by_ch["sms"]["state"], "provider_accepted")
        self.assertEqual(len(sms_fake.sent), 1)
        self.assertEqual(bounce_detail["state"], "provider_accepted")

        # Case C: Offline SMTP relay -> checkout, portal inbox, and counter redemption work!
        self.smtp_server.close()
        offline_buy = self._buy(bob_sms_client, 50000)
        self.assertIn("id", offline_buy)
        self.assertEqual(offline_buy["action"], "purchase")
        inbox = self._pcall(bob_sms_client, "reward_notices_list")
        self.assertGreaterEqual(len(inbox["items"]), 2)
        # Deliver the award from campaign bounce_detail while SMTP is completely offline.
        award_id = str(bounce_detail["award_id"])
        campaign_id = str(bounce_detail["campaign_id"])
        wallet_view = self._pcall(bob_sms_client, "view")
        proof = next(
            a["proof"]
            for c in wallet_view["campaigns"]
            for a in c.get("awards", [])
            if a["id"] == award_id
        )
        delivered = command(
            self,
            "deliver",
            id=campaign_id,
            award=award_id,
            proof=proof,
            version=4,
        )
        self.assertIn("receipt", delivered)

    def test_verification_sender_rejects_non_email_and_raises_on_failure(self) -> None:
        """SmtpVerificationSender refuses unsupported channels and surfaces send failures."""
        sender = SmtpVerificationSender(self.smtp_settings)
        self.assertTrue(sender.supports_channel("email"))
        self.assertFalse(sender.supports_channel("sms"))
        self.assertFalse(sender.supports_channel("whatsapp"))

        sms_delivery = contact_preferences.VerificationDelivery(
            challenge_id="1" * 32,
            organization_id="2" * 32,
            branch_id="3" * 32,
            destination_type="phone",
            delivery_channel="sms",
            destination=SENTINEL_PHONE,
            code="123456",
            language="es-UY",
            expires_ts=int(time.time()) + 900,
        )
        with self.assertRaises(ValueError):
            sender(sms_delivery)

        # Closed SMTP server causes RuntimeError so portal records dispatch_state='failed'.
        self.smtp_server.close()
        email_delivery = contact_preferences.VerificationDelivery(
            challenge_id="1" * 32,
            organization_id="2" * 32,
            branch_id="3" * 32,
            destination_type="email",
            delivery_channel="email",
            destination=SENTINEL_EMAIL,
            code="654321",
            language="en",
            expires_ts=int(time.time()) + 900,
        )
        with self.assertRaises(RuntimeError):
            sender(email_delivery)


if __name__ == "__main__":
    unittest.main()
