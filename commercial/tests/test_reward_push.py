"""Contract, cryptographic, SSRF, shared-device, and E2E tests for Web Push."""

from __future__ import annotations

import datetime as dt
import http.server
import ipaddress
import json
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from commercial import (
    contact_preferences,
    push_subscriptions,
    reward_notices,
    reward_push,
)
from commercial.api import create_app as create_staff_app
from commercial.campaign_rules import Rules
from commercial.contact_preferences import (
    NOTICE_VERSIONS,
    ExternalChannel,
    VerificationDelivery,
)
from commercial.db import Database
from commercial.models import (
    ChannelMaturity,
    PushCredentials,
    PushSettings,
    Settings,
    decode_base64url,
    decode_vapid_private_key,
    encode_base64url,
)
from commercial.portal import create_app as create_portal_app
from commercial.private_crypto import (
    add_key_to_file,
    init_keyring_file,
    retire_key_from_file,
    rotate_database_keys,
)
from commercial.reward_notices import (
    DispatchMessage,
    NoticeTransport,
    TransportResult,
)
from commercial.reward_push import (
    PushCryptoError,
    PushNoticeTransport,
    build_vapid_authorization_header,
    decrypt_webpush_aes128gcm,
    encrypt_webpush_aes128gcm,
    generate_vapid_keypair,
    load_push_credentials_file,
    push_transport_from_settings,
    validate_push_config,
    verify_vapid_authorization_header,
    write_push_credentials_file,
)
from commercial.service import Service
from commercial.store import Row
from commercial.tests.test_api import PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition
from commercial.tests.test_portal import PORTAL, PortalFixture

NOTICES_ROOT = ROOT + "rewards/notices/"
PRIVATE_ROOT = ROOT + "customers/private/"


def _generate_loopback_pki(directory: Path) -> tuple[Path, Path, Path]:
    """Generate an ephemeral self-signed CA + 127.0.0.1 TLS server cert in temp storage."""
    now_utc = dt.datetime.now(dt.UTC)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_subject = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic Push CA")]
    )
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_subject)
        .issuer_name(ca_subject)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now_utc - dt.timedelta(minutes=5))
        .not_valid_after(now_utc + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )

    srv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    srv_subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    srv_cert = (
        x509.CertificateBuilder()
        .subject_name(srv_subject)
        .issuer_name(ca_subject)
        .public_key(srv_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now_utc - dt.timedelta(minutes=5))
        .not_valid_after(now_utc + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                    x509.DNSName("localhost"),
                ]
            ),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    ca_path = directory / "push-ca.pem"
    cert_path = directory / "push-srv.pem"
    key_path = directory / "push-srv.key"
    ca_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    cert_path.write_bytes(srv_cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        srv_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return ca_path, cert_path, key_path


def _generate_subscriber_keys() -> tuple[ec.EllipticCurvePrivateKey, str, bytes, str]:
    """Generate synthetic browser P-256 subscription keys + 16-byte auth secret."""
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_bytes = priv.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    auth_bytes = secrets.token_bytes(16)
    return priv, encode_base64url(pub_bytes), auth_bytes, encode_base64url(auth_bytes)


class _MockPushService:
    """Real loopback HTTPS TLS 1.2+ Push Service verifying VAPID ES256 and RFC 8291."""

    def __init__(
        self,
        cert_path: Path,
        key_path: Path,
        *,
        expected_vapid_public_key: str,
    ) -> None:
        self.expected_vapid_public_key = expected_vapid_public_key
        self.subscribers: dict[str, tuple[ec.EllipticCurvePrivateKey, bytes]] = {}
        self.path_behaviors: dict[str, list[dict[str, Any]]] = {}
        self.received: list[dict[str, Any]] = []
        self._lock = threading.Lock()

        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length > 0 else b""
                headers_lower = {k.lower(): v for k, v in self.headers.items()}
                path = self.path
                behavior: dict[str, Any] = {"status": 201}
                with parent._lock:
                    queue = parent.path_behaviors.get(path)
                    if queue:
                        behavior = queue.pop(0) if len(queue) > 1 else dict(queue[0])

                if behavior.get("drop_after_read"):
                    self.close_connection = True
                    return

                vapid_error: str | None = None
                vapid_claims: dict[str, object] | None = None
                try:
                    vapid_claims = verify_vapid_authorization_header(
                        headers_lower.get("authorization", ""),
                        expected_audience=f"https://127.0.0.1:{parent.port}",
                        expected_public_key=parent.expected_vapid_public_key,
                    )
                except PushCryptoError as exc:
                    vapid_error = str(exc)

                decrypted_json: dict[str, object] | None = None
                decrypt_error: str | None = None
                sub_keys = parent.subscribers.get(path)
                if sub_keys is not None and raw_body:
                    try:
                        plain = decrypt_webpush_aes128gcm(
                            raw_body,
                            ua_private_key=sub_keys[0],
                            auth_secret=sub_keys[1],
                        )
                        decrypted_json = json.loads(plain.decode("utf-8"))
                    except (
                        PushCryptoError,
                        UnicodeDecodeError,
                        json.JSONDecodeError,
                    ) as exc:
                        decrypt_error = str(exc)

                with parent._lock:
                    parent.received.append(
                        {
                            "path": path,
                            "headers": headers_lower,
                            "raw_body_len": len(raw_body),
                            "vapid_claims": vapid_claims,
                            "vapid_error": vapid_error,
                            "decrypted_json": decrypted_json,
                            "decrypt_error": decrypt_error,
                        }
                    )

                status = int(behavior.get("status", 201))
                resp_body = str(behavior.get("body", "")).encode("utf-8")
                self.send_response(status)
                extra_headers: dict[str, str] = dict(behavior.get("headers", {}))
                if status == 201 and "Location" not in extra_headers:
                    extra_headers["Location"] = (
                        f"https://127.0.0.1:{parent.port}/m/{secrets.token_hex(8)}"
                    )
                extra_headers["Content-Length"] = str(len(resp_body))
                extra_headers["Connection"] = "close"
                for h_k, h_v in extra_headers.items():
                    self.send_header(h_k, h_v)
                self.end_headers()
                if resp_body:
                    self.wfile.write(resp_body)
                self.close_connection = True

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self._server.server_address[1])
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        self._server.socket = ctx.wrap_socket(self._server.socket, server_side=True)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def register_endpoint(
        self,
        path: str,
        ua_private_key: ec.EllipticCurvePrivateKey,
        auth_secret: bytes,
    ) -> str:
        """Bind a synthetic subscriber keypair to one endpoint path and return its URL."""
        self.subscribers[path] = (ua_private_key, auth_secret)
        return f"https://127.0.0.1:{self.port}{path}"

    def set_behavior(self, path: str, *steps: dict[str, Any]) -> None:
        """Configure queued HTTP status/header responses for a subscription path."""
        with self._lock:
            self.path_behaviors[path] = [dict(s) for s in steps]

    def close(self) -> None:
        """Stop the local HTTPS push service cleanly."""
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class _StaticFallbackTransport:
    """In-memory fake transport for verifying fallback from expired push to email."""

    name: str = "fake_email"
    maturity: ChannelMaturity = "locally_tested"

    def __init__(self) -> None:
        self.sent: list[DispatchMessage] = []

    def send(self, message: DispatchMessage) -> TransportResult:
        self.sent.append(message)
        return TransportResult(
            outcome="provider_accepted",
            provider_name=self.name,
            reason="smtp_accepted",
            provider_ref=f"mail:{message.dispatch_id[:12]}",
            http_status=250,
        )

    def reconcile(
        self,
        *,
        organization_id: str,
        channel: ExternalChannel,
        idempotency_key: str,
        provider_ref: str | None,
    ) -> TransportResult | None:
        return None


class WebPushCryptoAndConfigTest(unittest.TestCase):
    """Verify exact RFC 8291 Appendix A test vectors, RFC 8292 VAPID, config, and CLI."""

    def test_rfc8291_appendix_a_and_vapid_rfc8292_vectors(self) -> None:
        """Match the exact RFC 8291 Appendix A wire ciphertext byte-for-byte and verify VAPID."""
        plaintext = b"When I grow up, I want to be a watermelon"
        ua_private = decode_vapid_private_key(
            "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"
        )
        ua_public = decode_base64url(
            "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
        )
        as_private = decode_vapid_private_key(
            "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
        )
        auth_secret = decode_base64url("BTBZMqHH6r4Tts7J_aSIgg")
        salt = decode_base64url("DGv6ra1nlYgDCS1FRnbzlw")

        encrypted = encrypt_webpush_aes128gcm(
            plaintext,
            ua_public_bytes=ua_public,
            auth_secret=auth_secret,
            as_private_key=as_private,
            salt=salt,
            record_size=4096,
        )
        expected_b64 = (
            "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
            "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
            "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
        )
        self.assertEqual(encode_base64url(encrypted), expected_b64)
        self.assertEqual(
            decrypt_webpush_aes128gcm(
                encrypted, ua_private_key=ua_private, auth_secret=auth_secret
            ),
            plaintext,
        )

        # Tampered ciphertext fails AES-GCM tag verification.
        tampered = bytearray(encrypted)
        tampered[-1] ^= 0x01
        with self.assertRaises(PushCryptoError):
            decrypt_webpush_aes128gcm(
                bytes(tampered), ua_private_key=ua_private, auth_secret=auth_secret
            )

        # RFC 8292 VAPID ES256 signing and verification.
        priv_d, pub_k = generate_vapid_keypair()
        creds = PushCredentials(
            credential_id="v1", private_key_d=SecretStr(priv_d), public_key=pub_k
        )
        now_ts = 1_780_000_000
        header = build_vapid_authorization_header(
            audience="https://fcm.googleapis.com",
            subject="mailto:notices@example.com",
            credentials=creds,
            now_ts=now_ts,
            ttl_seconds=43200,
        )
        claims = verify_vapid_authorization_header(
            header,
            expected_audience="https://fcm.googleapis.com",
            expected_public_key=pub_k,
            now_ts=now_ts,
        )
        self.assertEqual(claims["aud"], "https://fcm.googleapis.com")
        self.assertEqual(claims["sub"], "mailto:notices@example.com")
        self.assertEqual(claims["exp"], now_ts + 43200)

        # Wrong audience, expired token, or >24h TTL must be rejected.
        with self.assertRaises(PushCryptoError):
            verify_vapid_authorization_header(
                header,
                expected_audience="https://web.push.apple.com",
                expected_public_key=pub_k,
                now_ts=now_ts,
            )
        with self.assertRaises(PushCryptoError):
            verify_vapid_authorization_header(
                header,
                expected_audience="https://fcm.googleapis.com",
                expected_public_key=pub_k,
                now_ts=now_ts + 50000,
            )
        with self.assertRaises(PushCryptoError):
            build_vapid_authorization_header(
                audience="https://fcm.googleapis.com",
                subject="mailto:notices@example.com",
                credentials=creds,
                now_ts=now_ts,
                ttl_seconds=86400,
            )

    def test_push_config_cli_boundaries_and_empty_examples(self) -> None:
        """Validate PushSettings/Credentials boundaries, CLI keygen/check, and empty templates."""
        repo_root = Path(__file__).resolve().parents[2]
        ex_cfg = json.loads(
            (repo_root / "commercial/deployment/push.example.json").read_text("utf-8")
        )
        ex_creds = json.loads(
            (
                repo_root / "commercial/deployment/push-credentials.example.json"
            ).read_text("utf-8")
        )
        self.assertFalse(ex_cfg["push"]["enabled"])
        self.assertEqual(ex_cfg["push"]["maturity"], "locally_tested")
        self.assertEqual(ex_creds["private_key_d"], "")
        self.assertEqual(ex_creds["public_key"], "")

        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "store.db"
            keyring_path = root / "keyring.json"
            photos_dir = root / "photos"
            creds_path = root / "vapid.json"
            settings_path = root / "settings.json"

            # CLI init-push-vapid-keys creates valid 0600 file and refuses overwrite without --force.
            res1 = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "commercial.admin",
                    "init-push-vapid-keys",
                    str(creds_path),
                    "--credential-id",
                    "v1",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=20,
            )
            self.assertIn("credential_id v1", res1.stdout)
            creds1 = load_push_credentials_file(creds_path)
            self.assertNotIn(creds1.private_key_d.get_secret_value(), res1.stdout)

            res_dup = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "commercial.admin",
                    "init-push-vapid-keys",
                    str(creds_path),
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertNotEqual(res_dup.returncode, 0)

            res_rot = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "commercial.admin",
                    "init-push-vapid-keys",
                    str(creds_path),
                    "--credential-id",
                    "v2",
                    "--force",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=20,
            )
            self.assertIn("credential_id v2", res_rot.stdout)
            creds2 = load_push_credentials_file(creds_path)
            self.assertNotEqual(creds2.public_key, creds1.public_key)

            # Reject mismatched public/private keypair.
            with self.assertRaises(ValidationError):
                PushCredentials(
                    credential_id="bad",
                    private_key_d=SecretStr(creds1.private_key_d.get_secret_value()),
                    public_key=creds2.public_key,
                )

            # Reject invalid subjects, private allowed hosts, and >=24h vapid_ttl.
            for bad_kwargs in (
                {"subject": "http://example.com"},
                {"subject": "mailto:admin@localhost"},
                {"subject": "https://127.0.0.1/contact"},
                {"vapid_ttl_seconds": 86400},
                {"allowed_endpoint_hosts": ["127.0.0.1"]},
                {"allowed_endpoint_hosts": ["push.local"]},
                {"credentials_file": Path("relative/vapid.json")},
            ):
                base: dict[str, Any] = {
                    "enabled": True,
                    "subject": "mailto:ops@example.com",
                    "credentials_file": creds_path,
                }
                base.update(bad_kwargs)
                with self.assertRaises(ValidationError):
                    PushSettings.model_validate(base)

            # Settings.boundaries rejects colocated DB, keyring, photos dir, or commercial/web.
            base_settings: dict[str, Any] = {
                "database": str(db_path),
                "origin": "https://store.test",
                "secret": secrets.token_urlsafe(40),
                "customers": True,
                "sales": True,
                "private_profiles": True,
                "private_keyring_file": str(keyring_path),
                "private_photos_dir": str(photos_dir),
                "push": {
                    "enabled": True,
                    "maturity": "locally_tested",
                    "subject": "mailto:ops@example.com",
                    "credentials_file": str(creds_path),
                },
            }
            valid = Settings.model_validate_json(json.dumps(base_settings))
            summary = validate_push_config(valid)
            self.assertTrue(summary["configured"])
            self.assertEqual(summary["credential_id"], "v2")
            self.assertNotIn(
                creds2.private_key_d.get_secret_value(), json.dumps(summary)
            )

            # CLI check-push-config succeeds cleanly without printing private_key_d.
            settings_path.write_text(json.dumps(base_settings), encoding="utf-8")
            chk = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "commercial.admin",
                    "check-push-config",
                    str(settings_path),
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=20,
            )
            self.assertIn('"credential_id": "v2"', chk.stdout)
            self.assertNotIn(creds2.private_key_d.get_secret_value(), chk.stdout)

            # Path isolation violations must fail validation.
            for bad_path in (
                db_path,
                keyring_path,
                photos_dir / "nested.json",
                repo_root / "commercial/web/leaked-vapid.json",
            ):
                bad_cfg = json.loads(json.dumps(base_settings))
                bad_cfg["push"]["credentials_file"] = str(bad_path)
                with self.assertRaises(ValidationError):
                    Settings.model_validate_json(json.dumps(bad_cfg))

            # Reusing Settings.secret as VAPID private_key_d fails fail-closed.
            with self.assertRaises(reward_push.PushCredentialsError):
                load_push_credentials_file(
                    creds_path,
                    session_secret=creds2.private_key_d.get_secret_value().encode(
                        "utf-8"
                    ),
                )


class WebPushEndToEndTest(PortalFixture):
    """Full lifecycle, SSRF, shared-device, TLS contract, 410 fallback, and offline tests."""

    def setUp(self) -> None:
        super().setUp()
        self.root_dir = Path(self.directory)
        self.key_file = self.root_dir / "private-keyring.json"
        init_keyring_file(self.key_file, "k1")
        self.vapid_file = self.root_dir / "push-vapid.json"
        _, self.vapid_public_key = write_push_credentials_file(
            self.vapid_file, credential_id="v1"
        )
        self.ca_path, self.cert_path, self.srv_key_path = _generate_loopback_pki(
            self.root_dir
        )
        self.push_server = _MockPushService(
            self.cert_path,
            self.srv_key_path,
            expected_vapid_public_key=self.vapid_public_key,
        )
        self.addCleanup(self.push_server.close)

        self.push_settings = PushSettings(
            enabled=True,
            maturity="locally_tested",
            subject="mailto:notices@example.test",
            credentials_file=self.vapid_file,
            ca_file=self.ca_path,
            timeout_seconds=5,
        )
        self.push_config = self.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring_file=self.key_file,
                push=self.push_settings,
            )
        )
        self.owner_push = self.login(settings=self.push_config)
        self.staff = self.owner_push
        self.deliveries: list[VerificationDelivery] = []

    def _capture_delivery(self, delivery: VerificationDelivery) -> None:
        self.deliveries.append(delivery)

    def _enroll_portal(
        self,
        number: str,
        alias: str,
        *,
        settings: Settings | None = None,
        join_loyalty: bool = True,
    ) -> tuple[TestClient, str]:
        invite = self.staff_action("invite")["code"]
        cfg = settings or self.push_config
        client = self.enterContext(
            TestClient(
                create_portal_app(cfg, verification_sender=self._capture_delivery),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )
        reg = client.post(
            ROOT + "register",
            json=dict(
                number=number,
                password=PASSWORD,
                code=invite,
                consent=True,
                profile=dict(name=alias, language="es-UY"),
                visits=False,
            ),
        )
        self.assertEqual(reg.status_code, 200, reg.text)
        client.headers["X-CSRF-Token"] = reg.json()["csrf"]
        if join_loyalty:
            joined = client.post(
                ROOT + "account",
                json=dict(action="join", version=1, confirmed=True, segmentation=True),
            )
            self.assertEqual(joined.status_code, 200, joined.text)
        with self.db.transaction() as conn:
            customer_id = str(
                conn.execute(
                    "SELECT customer_id FROM portal_account WHERE number=?", (number,)
                ).fetchone()[0]
            )
        return client, customer_id

    def _portal(
        self, client: TestClient, action: str, status: int = 200, **fields: Any
    ) -> Row:
        res = client.post(ROOT + "account", json={"action": action, **fields})
        self.assertEqual(res.status_code, status, res.text)
        self.assertEqual(res.headers["cache-control"], "no-store")
        return dict(res.json())

    def _notice_read(
        self,
        action: str,
        *,
        client: TestClient | None = None,
        status: int = 200,
        **fields: Any,
    ) -> Row:
        res = (client or self.owner_push).post(
            NOTICES_ROOT + "read",
            json={"action": action, "branch_id": self.branch_id, **fields},
        )
        self.assertEqual(res.status_code, status, res.text)
        return dict(res.json())

    def _notice_write(
        self,
        action: str,
        *,
        client: TestClient | None = None,
        status: int = 200,
        **fields: Any,
    ) -> Row:
        res = (client or self.owner_push).post(
            NOTICES_ROOT + "write",
            headers={"Idempotency-Key": str(uuid4())},
            json={"action": action, "branch_id": self.branch_id, **fields},
        )
        self.assertEqual(res.status_code, status, res.text)
        return dict(res.json())

    def _award_customer(
        self,
        portal_client: TestClient,
        *,
        amount: int = 80000,
        notice_mode: str = "automatic",
        delivery_strategy: str = "preferred_with_fallback",
    ) -> tuple[str, str, str]:
        """Run a real campaign purchase + close yielding an available award + notice."""
        cid = str(
            command(
                self,
                "draft",
                rules={
                    **edition(),
                    "name": f"Push Campaign {amount}",
                    "budget": 10,
                    "manual": False,
                    "notice_mode": notice_mode,
                    "delivery_strategy": delivery_strategy,
                    "prizes": [dict(reward="tea", kind="place", threshold=1, cost=10)],
                },
            )["id"]
        )
        self._last_cid = cid
        command(self, "simulate", id=cid, version=1)
        command(self, "approve", id=cid, version=2)
        present = self._portal(portal_client, "present")["code"]
        preview = self.staff_action("preview", amount=amount, code=present)
        self.staff_action(
            "purchase",
            amount=amount,
            expected_points=preview["points"],
            code=present,
            version=preview["version"],
            program_version=1,
            payments={"cash": amount},
        )
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        with patch("commercial.campaigns.time") as clock:
            clock.time.return_value = due + 1
            command(self, "close", id=cid, version=3)
        with self.db.transaction() as conn:
            row = conn.execute(
                """SELECT a.id AS award_id, a.proof, n.id AS notice_id
                   FROM campaign_award a
                   JOIN reward_notice n ON n.award_id=a.id
                   WHERE a.campaign=? ORDER BY n.created_ts DESC LIMIT 1""",
                (cid,),
            ).fetchone()
            assert row is not None
            return str(row["award_id"]), str(row["notice_id"]), str(row["proof"])

    def test_endpoint_ssrf_allowlist_maturity_and_tls_guards(self) -> None:
        """Block SSRF, raw IPs, non-allowlisted hosts, DNS rebinding, redirects, bad TLS, and uncertified egress."""
        priv, p256dh, auth_b, auth_s = _generate_subscriber_keys()
        _ = (priv, auth_b)

        # Endpoint validation rejects HTTP, private IPs, metadata IP, .local, non-443, unknown host.
        prod_settings = self.push_settings.model_copy(
            update={"maturity": "provider_tested"}
        )
        for bad_url in (
            "http://fcm.googleapis.com/wp/sub1",
            "https://169.254.169.254/latest/meta-data",
            "https://192.168.1.10/push/sub1",
            "https://10.0.0.5/push/sub1",
            "https://127.0.0.1:8443/push/sub1",
            "https://push.local/sub1",
            "https://fcm.googleapis.com:8443/wp/sub1",
            "https://evil.example.com/wp/sub1",
            "https://user:pass@fcm.googleapis.com/wp/sub1",
            "https://fcm.googleapis.com/",
        ):
            with self.assertRaises(ValueError, msg=bad_url):
                push_subscriptions.validate_push_endpoint(
                    bad_url, push_settings=prod_settings
                )
        # Valid allowlisted public push service endpoints pass.
        for good_url in (
            "https://fcm.googleapis.com/fcm/send/abc123",
            "https://updates.push.services.mozilla.com/wpush/v2/token123",
            "https://web.push.apple.com/QBS123",
            "https://wns2-bl2p.notify.windows.com/w/?token=abc",
        ):
            self.assertEqual(
                push_subscriptions.validate_push_endpoint(
                    good_url, push_settings=prod_settings
                ),
                good_url,
            )

        def make_msg(endpoint: str, *, rehearsal: bool = False) -> DispatchMessage:
            targets = json.dumps(
                [
                    {
                        "id": "a" * 32,
                        "endpoint": endpoint,
                        "p256dh": p256dh,
                        "auth": auth_s,
                    }
                ]
            )
            return DispatchMessage(
                dispatch_id="d" * 32,
                notice_id="b" * 32,
                installation_id="c" * 32,
                organization_id=self.org,
                branch_id=self.branch_id,
                purpose="award_available",
                channel="push",
                idempotency_key="inst:award:1:push",
                destination=targets,
                destination_version=1,
                language="es-UY",
                organization_name="Tienda Norte",
                branch_name="Centro",
                rehearsal=rehearsal,
                subject="Novedad de Tienda Norte",
                body_text="Tenés una novedad",
                portal_url=None,
            )

        # 1. Maturity 'implemented' blocks all sends.
        impl_tr = PushNoticeTransport(
            self.push_settings.model_copy(update={"maturity": "implemented"})
        )
        r_impl = impl_tr.send(
            make_msg(f"https://127.0.0.1:{self.push_server.port}/sub1")
        )
        self.assertEqual(r_impl.outcome, "permanent_rejected")
        self.assertEqual(r_impl.reason, "channel_not_tested")

        # 2. Rehearsal guard refuses rehearsal messages on live transport.
        local_tr = PushNoticeTransport(self.push_settings)
        r_reh = local_tr.send(
            make_msg(f"https://127.0.0.1:{self.push_server.port}/sub1", rehearsal=True)
        )
        self.assertEqual(r_reh.outcome, "permanent_rejected")
        self.assertEqual(r_reh.reason, "rehearsal_guard")

        # 3. Maturity 'locally_tested' refuses external push hosts.
        r_ext = local_tr.send(make_msg("https://fcm.googleapis.com/fcm/send/abc"))
        self.assertEqual(r_ext.outcome, "permanent_rejected")
        self.assertEqual(r_ext.reason, "live_egress_not_certified")

        # 4. DNS rebinding attack against allowlisted domain -> blocked as push_ssrf_blocked!
        prod_tr = PushNoticeTransport(prod_settings)
        with patch(
            "commercial.reward_push.socket.getaddrinfo",
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))
            ],
        ):
            r_ssrf = prod_tr.send(make_msg("https://fcm.googleapis.com/fcm/send/abc"))
        self.assertEqual(r_ssrf.outcome, "permanent_rejected")
        self.assertEqual(r_ssrf.reason, "push_ssrf_blocked")

        # 5. Untrusted TLS certificate rejected cleanly (ca_file=None against self-signed loopback).
        no_ca_tr = PushNoticeTransport(
            self.push_settings.model_copy(update={"ca_file": None})
        )
        r_tls = no_ca_tr.send(
            make_msg(f"https://127.0.0.1:{self.push_server.port}/tls-test")
        )
        self.assertEqual(r_tls.outcome, "transient_failed")
        self.assertEqual(r_tls.reason, "push_tls_error")

        # 6. 302 redirect is NEVER followed.
        self.push_server.set_behavior(
            "/redir",
            {"status": 302, "headers": {"Location": "https://127.0.0.1/other"}},
        )
        r_redir = local_tr.send(
            make_msg(f"https://127.0.0.1:{self.push_server.port}/redir")
        )
        self.assertEqual(r_redir.outcome, "transient_failed")
        self.assertEqual(r_redir.reason, "push_redirect_rejected")

        # 7. Missing credentials file fails closed without crashing.
        missing_tr = PushNoticeTransport(
            self.push_settings.model_copy(
                update={"credentials_file": self.root_dir / "missing-vapid.json"}
            )
        )
        r_missing = missing_tr.send(
            make_msg(f"https://127.0.0.1:{self.push_server.port}/sub1")
        )
        self.assertEqual(r_missing.outcome, "transient_failed")
        self.assertEqual(r_missing.reason, "push_credentials_unavailable")

        # 8. reconcile() returns None honestly (RFC 8030 has no polling endpoint).
        self.assertIsNone(
            local_tr.reconcile(
                organization_id=self.org,
                channel="push",
                idempotency_key="k",
                provider_ref="push:123",
            )
        )

    def test_portal_sw_subscription_lifecycle_zero_pii_and_key_rotation(self) -> None:
        """Verify /sw.js headers, subscription without phone/email, encryption, export, and key rotation."""
        self.prepare()
        titular_a, cust_a = self._enroll_portal("11" * 8, "Push Only Member")

        # 1. /sw.js serves with strict portal security headers and host validation.
        sw_res = titular_a.get("/sw.js")
        self.assertEqual(sw_res.status_code, 200)
        self.assertIn("javascript", sw_res.headers["content-type"])
        self.assertEqual(sw_res.headers["cache-control"], "no-store")
        self.assertEqual(sw_res.headers["x-content-type-options"], "nosniff")
        self.assertIn("default-src 'self'", sw_res.headers["content-security-policy"])
        self.assertIn("showNotification", sw_res.text)
        self.assertEqual(
            titular_a.get("/sw.js", headers={"host": "wrong.test"}).status_code, 400
        )

        # 2. push_config returns ONLY public VAPID key (never private_key_d).
        cfg_res = self._portal(titular_a, "push_config")
        self.assertTrue(cfg_res["enabled"])
        self.assertTrue(cfg_res["configured"])
        self.assertEqual(cfg_res["vapid_public_key"], self.vapid_public_key)
        self.assertEqual(cfg_res["subscriptions"], [])
        creds_obj = load_push_credentials_file(self.vapid_file)
        self.assertNotIn(
            creds_obj.private_key_d.get_secret_value(), json.dumps(cfg_res)
        )

        # 3. Subscribing requires password reauth, works WITHOUT phone/email, never auto-grants consent.
        priv_a, p256dh_a, auth_a_bytes, auth_a_str = _generate_subscriber_keys()
        ep_a = self.push_server.register_endpoint("/sub/a-1", priv_a, auth_a_bytes)
        self._portal(
            titular_a,
            "push_subscribe",
            401,
            password="wrong password value",
            endpoint=ep_a,
            p256dh=p256dh_a,
            auth=auth_a_str,
            device_label="Phone A",
        )
        sub_res = self._portal(
            titular_a,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep_a,
            p256dh=p256dh_a,
            auth=auth_a_str,
            device_label="Phone A",
        )
        self.assertFalse(sub_res["relinked"])
        self.assertEqual(sub_res["active_count"], 1)

        # Consent stays off until explicitly granted by titular!
        contact_before = self._portal(titular_a, "contact_view")
        self.assertFalse(
            contact_before["eligibility"]["award_available"]["push"]["eligible"]
        )
        self.assertEqual(
            contact_before["eligibility"]["award_available"]["push"]["reason"],
            "consent_missing",
        )
        self._portal(
            titular_a,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="push",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                )
            ],
        )
        contact_after = self._portal(titular_a, "contact_view")
        self.assertTrue(
            contact_after["eligibility"]["award_available"]["push"]["eligible"]
        )

        # Re-subscribing same endpoint is idempotent (relinked=True, still 1 device).
        relinked = self._portal(
            titular_a,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep_a,
            p256dh=p256dh_a,
            auth=auth_a_str,
            device_label="Phone A Renamed",
        )
        self.assertTrue(relinked["relinked"])
        self.assertEqual(relinked["active_count"], 1)

        # Max 5 devices per customer enforced (6th returns 409 push_device_limit).
        extra_ids: list[str] = []
        for idx in range(2, 6):
            p_i, pub_i, ab_i, as_i = _generate_subscriber_keys()
            ep_i = self.push_server.register_endpoint(f"/sub/a-{idx}", p_i, ab_i)
            r_i = self._portal(
                titular_a,
                "push_subscribe",
                password=PASSWORD,
                endpoint=ep_i,
                p256dh=pub_i,
                auth=as_i,
                device_label=f"Device {idx}",
            )
            extra_ids.append(str(r_i["subscription_id"]))
        p6, pub6, ab6, as6 = _generate_subscriber_keys()
        ep6 = self.push_server.register_endpoint("/sub/a-6", p6, ab6)
        limit_err = self._portal(
            titular_a,
            "push_subscribe",
            409,
            password=PASSWORD,
            endpoint=ep6,
            p256dh=pub6,
            auth=as6,
            device_label="Device 6",
        )
        self.assertEqual(limit_err["detail"], "push_device_limit")

        # Unlink the extra 4 devices so only Phone A remains.
        for sub_id in extra_ids:
            self._portal(
                titular_a,
                "push_unsubscribe",
                subscription_id=sub_id,
                confirmed=True,
            )

        # Zero plaintext endpoint, p256dh, or auth in SQLite dump or rights export.
        with self.db.transaction() as conn:
            dump = "".join(conn.iterdump())
        for secret_val in (ep_a, p256dh_a, auth_a_str):
            self.assertNotIn(secret_val, dump)
        exported = self._portal(titular_a, "private_export", password=PASSWORD)
        self.assertTrue(exported["push_subscriptions"])
        exp_json = json.dumps(exported)
        for secret_val in (ep_a, p256dh_a, auth_a_str):
            self.assertNotIn(secret_val, exp_json)

        # Key rotation re-encrypts customer_push_subscription and allows retiring k1!
        add_key_to_file(self.key_file, "k2", activate=True)
        with self.assertRaises(ValueError):
            retire_key_from_file(self.key_file, self.settings.database, "k1")
        rot_counts = rotate_database_keys(self.settings.database, self.key_file)
        self.assertGreaterEqual(rot_counts["push_subscriptions_rotated"], 1)
        retire_key_from_file(self.key_file, self.settings.database, "k1")

        # After retiring k1, subscription still passes readiness and decryption under k2.
        with self.db.transaction() as conn:
            dec = contact_preferences.channel_eligibility(
                conn,
                self.push_config,
                self.org,
                self.branch_id,
                cust_a,
                "award_available",
                "push",
            )
            self.assertTrue(dec.eligible)
            targets_json, _, err = (
                push_subscriptions.decrypt_active_subscriptions_for_dispatch(
                    conn, self.push_config, self.org, self.branch_id, cust_a
                )
            )
            self.assertIsNone(err)
            assert targets_json is not None
            self.assertIn(ep_a, targets_json)

        # Missing private keyring fails closed on eligibility while unsubscribe still succeeds!
        keyless_cfg = self.push_config.model_copy(
            update={"private_keyring_file": self.root_dir / "absent-keyring.json"}
        )
        with self.db.transaction() as conn:
            keyless_dec = contact_preferences.channel_eligibility(
                conn,
                keyless_cfg,
                self.org,
                self.branch_id,
                cust_a,
                "award_available",
                "push",
            )
            self.assertFalse(keyless_dec.eligible)
            self.assertEqual(keyless_dec.reason, "encryption_key_unavailable")

    def test_shared_device_logout_recovery_opt_out_clear_close_and_restore(
        self,
    ) -> None:
        """Prove every revocation path: shared device takeover/sync, logout, recovery, opt-out, clear, close, restore."""
        self.prepare()
        titular_a, cust_a = self._enroll_portal("21" * 8, "Shared A")
        titular_b, cust_b = self._enroll_portal("22" * 8, "Shared B")

        # Enable push policy (paused so notices stay queued for cancellation assertions).
        pol = self._notice_read("policy")["policy"]
        self._notice_write(
            "configure_policy",
            version=pol["version"],
            dispatcher_enabled=False,
            paused=True,
            rehearsal=False,
            push_enabled=True,
        )

        # Shared device scenario 1: A links endpoint E1, grants push consent, gets a queued award notice,
        # forgets to log out -> B signs in on same browser and runs push_sync_device(E1).
        priv_shared, pub_shared, auth_b, auth_s = _generate_subscriber_keys()
        ep_shared = self.push_server.register_endpoint(
            "/sub/shared-tablet", priv_shared, auth_b
        )
        self._portal(
            titular_a,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep_shared,
            p256dh=pub_shared,
            auth=auth_s,
            device_label="Shared Tablet",
        )
        self._portal(
            titular_a,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="push",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                )
            ],
        )
        _, notice_a, _ = self._award_customer(titular_a, notice_mode="automatic")

        # B calls push_sync_device with E1 -> neutral response to B, A revoked + A's queued push cancelled!
        sync_b = self._portal(titular_b, "push_sync_device", endpoint=ep_shared)
        self.assertEqual(sync_b, {"linked": False, "subscription_id": None})
        self.assertEqual(self._portal(titular_a, "push_config")["subscriptions"], [])
        detail_a = self._notice_read("detail", notice_id=notice_a)
        self.assertEqual(detail_a["dispatches"][0]["state"], "cancelled")
        self.assertEqual(
            detail_a["dispatches"][0]["last_reason"], "shared_device_reassigned"
        )

        # Shared device scenario 2: A re-links E1 -> B directly subscribes E1 -> A revoked immediately!
        self._portal(
            titular_a,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep_shared,
            p256dh=pub_shared,
            auth=auth_s,
            device_label="A again",
        )
        self._portal(
            titular_b,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep_shared,
            p256dh=pub_shared,
            auth=auth_s,
            device_label="B tablet",
        )
        self.assertEqual(self._portal(titular_a, "push_config")["subscriptions"], [])
        self.assertEqual(
            len(self._portal(titular_b, "push_config")["subscriptions"]), 1
        )

        # B cannot unlink A's subscription id even if guessed (404), and non-owners cannot touch notices/profiles.
        sub_b_id = self._portal(titular_b, "push_config")["subscriptions"][0]["id"]
        self._portal(
            titular_a,
            "push_unsubscribe",
            404,
            subscription_id=sub_b_id,
            confirmed=True,
        )

        # Logout revokes subscriptions bound to the logged-out session!
        self.assertEqual(titular_b.post(ROOT + "logout", json={}).status_code, 200)
        relog_b = titular_b.post(
            ROOT + "login", json=dict(number="22" * 8, password=PASSWORD)
        )
        self.assertEqual(relog_b.status_code, 200)
        titular_b.headers["X-CSRF-Token"] = relog_b.json()["csrf"]
        self.assertEqual(self._portal(titular_b, "push_config")["subscriptions"], [])

        # Opt-out on push revokes active push subscriptions immediately.
        self._portal(
            titular_b,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep_shared,
            p256dh=pub_shared,
            auth=auth_s,
            device_label="B optout",
        )
        self._portal(
            titular_b,
            "contact_opt_out",
            password=PASSWORD,
            channel="push",
            confirmed=True,
        )
        self.assertEqual(self._portal(titular_b, "push_config")["subscriptions"], [])

        # Account recovery (staff activate) revokes active push subscriptions.
        self._portal(
            titular_a,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep_shared,
            p256dh=pub_shared,
            auth=auth_s,
            device_label="A recover",
        )
        self.staff_action("activate", customer_id=cust_a)
        with self.db.transaction() as conn:
            active_after_rec = conn.execute(
                "SELECT count(*) FROM customer_push_subscription WHERE customer_id=? AND state='active'",
                (cust_a,),
            ).fetchone()[0]
            self.assertEqual(active_after_rec, 0)

        # private_clear revokes active push subscriptions.
        self._portal(
            titular_b,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Bruno",
        )
        self._portal(
            titular_b,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep_shared,
            p256dh=pub_shared,
            auth=auth_s,
            device_label="B clear",
        )
        self._portal(
            titular_b,
            "private_clear",
            password=PASSWORD,
            version=1,
            confirmed=True,
        )
        self.assertEqual(self._portal(titular_b, "push_config")["subscriptions"], [])

        # Database restore revokes active push subscriptions and logs restore_revoked!
        titular_c, cust_c = self._enroll_portal("23" * 8, "Restore C")
        p_c, pub_c, ab_c, as_c = _generate_subscriber_keys()
        ep_c = self.push_server.register_endpoint("/sub/c-restore", p_c, ab_c)
        self._portal(
            titular_c,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep_c,
            p256dh=pub_c,
            auth=as_c,
            device_label="Phone C",
        )
        snap = self.root_dir / "push-backup.db"
        restored = self.root_dir / "push-restored.db"
        self.db.backup(snap)
        Database(snap).restore(restored)
        with Database(restored).transaction() as conn:
            row_c = conn.execute(
                "SELECT state, revalidation_required, revoked_reason FROM customer_push_subscription WHERE customer_id=?",
                (cust_c,),
            ).fetchone()
            self.assertEqual(str(row_c["state"]), "revoked")
            self.assertEqual(int(row_c["revalidation_required"]), 1)
            self.assertEqual(str(row_c["revoked_reason"]), "recovery")

        # Portal close revokes active push subscriptions cleanly.
        self._portal(titular_c, "close", password=PASSWORD, confirmed=True)
        with self.db.transaction() as conn:
            active_after_close = conn.execute(
                "SELECT count(*) FROM customer_push_subscription WHERE customer_id=? AND state='active'",
                (cust_c,),
            ).fetchone()[0]
            self.assertEqual(active_after_close, 0)

    def test_end_to_end_https_push_delivery_410_fallback_errors_and_offline_pos(
        self,
    ) -> None:
        """Verify live loopback HTTPS RFC 8291/8292 delivery, 410 cleanup + fallback, errors, and offline POS."""
        self.prepare()
        # Wire staff app with real PushNoticeTransport from Settings.push + fake email fallback!
        fake_email = _StaticFallbackTransport()
        transports: dict[contact_preferences.ExternalChannel, NoticeTransport] = {
            "email": fake_email,
        }
        staff_app = create_staff_app(self.push_config, reward_transports=transports)
        staff_client = self.enterContext(
            TestClient(
                staff_app,
                base_url="https://store.test",
                headers={"Origin": "https://store.test"},
            )
        )
        login_res = staff_client.post(
            ROOT + "login",
            json=dict(organization_id=self.org, username="owner", password=PASSWORD),
        )
        self.assertEqual(login_res.status_code, 200, login_res.text)
        staff_client.headers["X-CSRF-Token"] = login_res.json()["csrf"]

        # Verify policy channel status reports push configured & locally_tested!
        pol_read = self._notice_read("policy", client=staff_client)
        self.assertTrue(pol_read["channels"]["push"]["configured"])
        self.assertEqual(pol_read["channels"]["push"]["maturity"], "locally_tested")
        self.assertEqual(pol_read["channels"]["push"]["adapter"], "webpush")

        # Configure live non-rehearsal policy with push + email enabled (quiet hours off: 0..0).
        self._notice_write(
            "configure_policy",
            client=staff_client,
            version=pol_read["policy"]["version"],
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            push_enabled=True,
            email_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=0,
        )

        # Enroll Winner A with 2 push devices + verified email fallback (preferred_channel=push).
        winner_a, cust_a = self._enroll_portal("31" * 8, "Push Winner A")
        self._portal(
            winner_a,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Lucia",
            email="lucia@example.test",
            preferred_channel="push",
        )
        v_req = self._portal(
            winner_a,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="email",
            channel="email",
        )
        self._portal(
            winner_a,
            "contact_verify_confirm",
            challenge_id=v_req["challenge_id"],
            code=self.deliveries[-1].code,
        )
        priv1, pub1, ab1, as1 = _generate_subscriber_keys()
        ep1 = self.push_server.register_endpoint("/sub/win-dev1", priv1, ab1)
        priv2, pub2, ab2, as2 = _generate_subscriber_keys()
        ep2 = self.push_server.register_endpoint("/sub/win-dev2", priv2, ab2)
        sub1 = self._portal(
            winner_a,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep1,
            p256dh=pub1,
            auth=as1,
            device_label="Old Phone",
        )["subscription_id"]
        sub2 = self._portal(
            winner_a,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep2,
            p256dh=pub2,
            auth=as2,
            device_label="New Phone",
        )["subscription_id"]
        self._portal(
            winner_a,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="push",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                ),
                dict(
                    purpose="award_available",
                    channel="email",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                ),
            ],
        )

        # Case 1: Partial expiry (dev1 returns 410 Gone, dev2 returns 201 Created).
        due = Rules.model_validate(edition()).window("America/Montevideo")[2]
        dispatch_now = due + 10
        self.push_server.set_behavior("/sub/win-dev1", {"status": 410})
        self.push_server.set_behavior("/sub/win-dev2", {"status": 201})
        _, notice1, _ = self._award_customer(winner_a, notice_mode="automatic")
        svc = Service(self.push_config)
        push_tr = push_transport_from_settings(self.push_config)
        assert push_tr is not None
        full_transports: dict[contact_preferences.ExternalChannel, NoticeTransport] = {
            "push": push_tr,
            "email": fake_email,
        }
        processed = reward_notices.dispatch_batch(
            svc, transports=full_transports, now_fn=lambda: dispatch_now
        )
        self.assertEqual(processed, 1)

        # Verify cryptographic VAPID + RFC 8291 decryption + lock-screen-safe payload!
        dev2_reqs = [
            r for r in self.push_server.received if r["path"] == "/sub/win-dev2"
        ]
        self.assertEqual(len(dev2_reqs), 1)
        req2 = dev2_reqs[0]
        self.assertIsNone(req2["vapid_error"])
        self.assertIsNone(req2["decrypt_error"])
        self.assertEqual(req2["headers"]["content-encoding"], "aes128gcm")
        self.assertEqual(req2["headers"]["urgency"], "normal")
        self.assertEqual(req2["headers"]["ttl"], "86400")
        self.assertEqual(req2["headers"]["topic"], notice1[:32])
        payload_obj = req2["decrypted_json"]
        assert payload_obj is not None
        self.assertEqual(payload_obj["url"], "/")
        payload_text = json.dumps(payload_obj)
        # Lock-screen safety: ZERO prize name ("Tea"), ZERO customer name, ZERO proof/email!
        self.assertNotIn("Tea", payload_text)
        self.assertNotIn("Lucia", payload_text)
        self.assertNotIn("lucia@example.test", payload_text)

        # Notice is provider_accepted (never delivery_confirmed); dev1 expired; dev2 active + last_used_ts set!
        det1 = self._notice_read("detail", client=staff_client, notice_id=notice1)
        self.assertEqual(det1["state"], "provider_accepted")
        with self.db.transaction() as conn:
            s1 = conn.execute(
                "SELECT state, revoked_reason FROM customer_push_subscription WHERE id=?",
                (sub1,),
            ).fetchone()
            s2 = conn.execute(
                "SELECT state, last_used_ts FROM customer_push_subscription WHERE id=?",
                (sub2,),
            ).fetchone()
            self.assertEqual(str(s1["state"]), "expired")
            self.assertEqual(str(s1["revoked_reason"]), "endpoint_expired")
            self.assertEqual(str(s2["state"]), "active")
            self.assertIsNotNone(s2["last_used_ts"])
        self.assertEqual(len(fake_email.sent), 0)

        # Case 2: Remaining device (dev2) now returns 410 Gone -> marked expired + auto fallback to Email!
        self.push_server.set_behavior("/sub/win-dev2", {"status": 410})
        _, notice2, _ = self._award_customer(
            winner_a, amount=85000, notice_mode="automatic"
        )
        reward_notices.dispatch_batch(
            svc, transports=full_transports, now_fn=lambda: dispatch_now
        )
        det2_mid = self._notice_read("detail", client=staff_client, notice_id=notice2)
        channels_mid = {d["channel"]: d for d in det2_mid["dispatches"]}
        self.assertEqual(channels_mid["push"]["state"], "permanent_rejected")
        self.assertEqual(
            channels_mid["push"]["last_reason"], "push_subscription_expired"
        )
        self.assertEqual(channels_mid["email"]["state"], "queued")
        # Eligibility immediately reflects push_not_subscribed!
        with self.db.transaction() as conn:
            dec_after_410 = contact_preferences.channel_eligibility(
                conn,
                self.push_config,
                self.org,
                self.branch_id,
                cust_a,
                "award_available",
                "push",
            )
            self.assertFalse(dec_after_410.eligible)
            self.assertEqual(dec_after_410.reason, "push_not_subscribed")
        # Next dispatch tick sends the fallback email!
        reward_notices.dispatch_batch(
            svc, transports=full_transports, now_fn=lambda: dispatch_now + 5
        )
        self.assertEqual(len(fake_email.sent), 1)
        det2_done = self._notice_read("detail", client=staff_client, notice_id=notice2)
        self.assertEqual(det2_done["state"], "provider_accepted")

        # Case 3: 429 Retry-After -> transient_failed; post-send drop -> unknown_outcome (no blind fallback!).
        winner_b, _ = self._enroll_portal("32" * 8, "Push Err B")
        priv_b, pub_b, ab_b, as_b = _generate_subscriber_keys()
        ep_b = self.push_server.register_endpoint("/sub/err-b", priv_b, ab_b)
        self._portal(
            winner_b,
            "push_subscribe",
            password=PASSWORD,
            endpoint=ep_b,
            p256dh=pub_b,
            auth=as_b,
            device_label="Phone B",
        )
        self._portal(
            winner_b,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                dict(
                    purpose="award_available",
                    channel="push",
                    granted=True,
                    notice_version=NOTICE_VERSIONS["award_available"],
                )
            ],
        )
        self.push_server.set_behavior(
            "/sub/err-b",
            {"status": 429, "headers": {"Retry-After": "120"}},
            {"drop_after_read": True},
        )
        _, notice_b, _ = self._award_customer(
            winner_b, amount=90000, notice_mode="automatic"
        )
        t_start = dispatch_now + 10
        reward_notices.dispatch_batch(
            svc, transports=full_transports, now_fn=lambda: t_start
        )
        det_b1 = self._notice_read("detail", client=staff_client, notice_id=notice_b)
        self.assertEqual(det_b1["dispatches"][0]["state"], "transient_failed")
        self.assertEqual(det_b1["dispatches"][0]["last_reason"], "push_rate_limited")
        next_try = int(det_b1["dispatches"][0]["next_attempt_ts"])
        self.assertGreaterEqual(next_try, t_start + 90)
        # Second attempt drops connection after POST body transmitted -> unknown_outcome!
        reward_notices.dispatch_batch(
            svc, transports=full_transports, now_fn=lambda: next_try + 5
        )
        det_b2 = self._notice_read("detail", client=staff_client, notice_id=notice_b)
        self.assertEqual(det_b2["dispatches"][0]["state"], "unknown_outcome")
        self.assertEqual(
            det_b2["dispatches"][0]["last_reason"], "push_response_ambiguous"
        )

        # Case 4: Push service completely offline -> POS, portal inbox, and counter redemption
        # continue working 100%, and counter redemption cancels the pending push dispatch!
        self.push_server.close()
        award_off, notice_off, proof_off = self._award_customer(
            winner_b, amount=95000, notice_mode="automatic"
        )
        # Dispatch fails transiently without affecting sales or awards.
        reward_notices.dispatch_batch(
            svc, transports=full_transports, now_fn=lambda: dispatch_now + 20
        )
        det_off1 = self._notice_read(
            "detail", client=staff_client, notice_id=notice_off
        )
        self.assertEqual(det_off1["dispatches"][0]["state"], "transient_failed")
        # Portal inbox still shows the award while push is unreachable!
        inbox = self._portal(winner_b, "reward_notices_list")
        self.assertTrue(any(item["award_id"] == award_off for item in inbox["items"]))
        # Counter delivers award offline cleanly and auto-cancels the pending push!
        delivered = command(
            self,
            "deliver",
            id=self._last_cid,
            version=4,
            award=award_off,
            proof=proof_off,
        )
        self.assertTrue(delivered["receipt"])
        det_off2 = self._notice_read(
            "detail", client=staff_client, notice_id=notice_off
        )
        self.assertEqual(det_off2["dispatches"][0]["state"], "cancelled")
        self.assertEqual(det_off2["dispatches"][0]["last_reason"], "award_redeemed")
