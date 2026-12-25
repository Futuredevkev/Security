"""Contract, TLS, template, webhook, opt-out, OTP, and E2E tests for WhatsApp Cloud API."""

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
    reward_whatsapp,
)
from commercial.campaign_rules import Rules
from commercial.contact_preferences import ExternalChannel, VerificationDelivery
from commercial.models import (
    PrivateKeyring,
    Settings,
    WhatsAppAuthTemplateSpec,
    WhatsAppCredentials,
    WhatsAppSettings,
    WhatsAppTemplateSpec,
)
from commercial.reward_notices import DispatchMessage, NoticeTransport
from commercial.reward_whatsapp import (
    WhatsAppNoticeTransport,
    WhatsAppTemplateError,
    WhatsAppVerificationSender,
    apply_verified_whatsapp_webhook_in_tx,
    build_auth_template_payload,
    build_reward_template_payload,
    validate_whatsapp_config,
    verify_whatsapp_webhook_signature,
    write_whatsapp_credentials_file,
)
from commercial.service import Refusal, Service
from commercial.store import Row
from commercial.tests.test_api import ORIGIN, PASSWORD, ROOT
from commercial.tests.test_campaigns import command, edition
from commercial.tests.test_portal import PORTAL, PortalFixture
from commercial.tests.test_reward_notices import FakeTransport

SENTINEL_PHONE = "+59899445566"
SENTINEL_PHONE_DIGITS = "59899445566"
SENTINEL_EMAIL = "winner.wa.fallback@example.test"
SENTINEL_ACCESS_TOKEN = "EAAGSyntheticSystemUserToken-00112233445566778899"
SENTINEL_APP_SECRET = "MetaAppSecretSynthetic-9988776655443322"
WABA_ID = "102938475610293"
PHONE_NUMBER_ID = "554433221100998"


def _make_keyring(key_id: str = "k1") -> PrivateKeyring:
    raw = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    return PrivateKeyring.model_validate(
        {"active_key_id": key_id, "keys": {key_id: raw}}
    )


def _generate_loopback_pki(directory: Path) -> tuple[Path, Path, Path, Path]:
    """Generate an ephemeral CA, loopback server cert, server key, and untrusted CA."""
    now_dt = datetime.datetime.now(datetime.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic WhatsApp CA")]
    )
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
    wrong_name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Wrong WhatsApp CA")]
    )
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


def _sign_meta_webhook(raw_body: bytes, app_secret: str) -> str:
    digest = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _default_reward_templates(
    *, include_portal_url_param: bool = False
) -> dict[str, dict[str, dict[str, object]]]:
    return {
        "award_available": {
            "es-UY": {
                "name": "reward_available_neutral_es",
                "language_code": "es",
                "include_portal_url_param": include_portal_url_param,
            },
            "en": {
                "name": "reward_available_neutral_en",
                "language_code": "en_US",
                "include_portal_url_param": include_portal_url_param,
            },
        },
        "award_reminder": {
            "default": {
                "name": "reward_reminder_neutral",
                "language_code": "es",
                "include_portal_url_param": False,
            }
        },
    }


def _default_auth_templates() -> dict[str, dict[str, object]]:
    return {
        "es-UY": {
            "name": "contact_verify_otp_es",
            "language_code": "es",
            "include_copy_code_button": True,
        },
        "en": {
            "name": "contact_verify_otp_en",
            "language_code": "en_US",
            "include_copy_code_button": False,
        },
    }


def _sample_dispatch_message(**overrides: Any) -> DispatchMessage:
    params: dict[str, Any] = {
        "dispatch_id": "d" * 32,
        "notice_id": "n" * 32,
        "installation_id": "i" * 32,
        "organization_id": "o" * 32,
        "branch_id": "b" * 32,
        "purpose": "award_available",
        "channel": "whatsapp",
        "idempotency_key": f"{'i' * 32}:{'a' * 32}:award_available:1:whatsapp",
        "destination": SENTINEL_PHONE,
        "destination_version": 1,
        "language": "es-UY",
        "organization_name": "Mercado Central",
        "branch_name": "Pocitos",
        "rehearsal": False,
        "subject": "Novedad de Mercado Central",
        "body_text": "Tenés una novedad de Mercado Central.",
        "portal_url": None,
    }
    params.update(overrides)
    return DispatchMessage(**params)


@dataclass
class RecordedWaRequest:
    """Captured request details on the local TLS WhatsApp Cloud API test server."""

    method: str
    path: str
    headers: dict[str, str]
    body: bytes
    json_body: dict[str, Any] | None


@dataclass
class ScriptedWaAction:
    """One scripted response or transport failure on the local TLS test server."""

    status: int = 200
    json_body: dict[str, Any] | None = None
    raw_body: bytes | None = None
    headers: dict[str, str] | None = None
    drop_after_read: bool = False


class LocalHttpsWhatsAppServer:
    """Real TLS 1.2+ loopback HTTP server implementing Meta Cloud API /messages."""

    def __init__(self, cert_path: Path, key_path: Path) -> None:
        self._cert_path = cert_path
        self._key_path = key_path
        self.expected_token: str | None = None
        self.requests: list[RecordedWaRequest] = []
        self.scripted: list[ScriptedWaAction] = []
        self._lock = threading.Lock()
        self._counter = 0

        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b""
                headers_lower = {k.lower(): v for k, v in self.headers.items()}
                try:
                    parsed_json = json.loads(raw.decode("utf-8")) if raw else None
                except (UnicodeDecodeError, json.JSONDecodeError):
                    parsed_json = None
                with parent._lock:
                    parent.requests.append(
                        RecordedWaRequest(
                            method="POST",
                            path=self.path,
                            headers=headers_lower,
                            body=raw,
                            json_body=(
                                parsed_json if isinstance(parsed_json, dict) else None
                            ),
                        )
                    )
                    action = parent.scripted.pop(0) if parent.scripted else None
                    expected_tok = parent.expected_token
                    parent._counter += 1
                    seq = parent._counter

                if action is not None and action.drop_after_read:
                    self.connection.close()
                    return

                if expected_tok is not None:
                    auth_hdr = headers_lower.get("authorization", "")
                    if auth_hdr != f"Bearer {expected_tok}":
                        self._write_json(
                            401,
                            {
                                "error": {
                                    "message": "Invalid OAuth access token.",
                                    "type": "OAuthException",
                                    "code": 190,
                                }
                            },
                        )
                        return

                if action is not None:
                    if action.raw_body is not None:
                        self._write_bytes(
                            action.status,
                            action.raw_body,
                            extra_headers=action.headers,
                        )
                    else:
                        self._write_json(
                            action.status,
                            action.json_body or {},
                            extra_headers=action.headers,
                        )
                    return

                recipient = (
                    str(parsed_json.get("to") or "")
                    if isinstance(parsed_json, dict)
                    else ""
                )
                # Real Meta wamid style containing base64 padding '=' and '+'!
                wamid = (
                    f"wamid.HBgL{seq:04d}MTU5ODk5NDQ1NTY2FQIAERgSQTRBNjU5OUFFRTAzODEw+"
                    f"{seq:02d}=="
                )
                self._write_json(
                    200,
                    {
                        "messaging_product": "whatsapp",
                        "contacts": [{"input": recipient, "wa_id": recipient}],
                        "messages": [{"id": wamid, "message_status": "accepted"}],
                    },
                )

            def _write_json(
                self,
                status: int,
                payload: dict[str, Any],
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self._write_bytes(status, raw, extra_headers=extra_headers)

            def _write_bytes(
                self,
                status: int,
                raw: bytes,
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Connection", "close")
                if extra_headers:
                    for key, value in extra_headers.items():
                        self.send_header(key, value)
                self.end_headers()
                self.wfile.write(raw)

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        self._httpd.socket = ctx.wrap_socket(self._httpd.socket, server_side=True)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._stopped = False

    @property
    def base_url(self) -> str:
        port = self._httpd.server_address[1]
        return f"https://127.0.0.1:{port}"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=3)


class TestWhatsAppConfigAndTemplates(unittest.TestCase):
    """Validate WhatsApp models, secret isolation, CLI helpers, and template rules."""

    def test_settings_validation_boundaries_cli_and_examples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "store.db"
            keyring_path = root / "keyring.json"
            photos_dir = root / "photos"
            creds_path = root / "wa-creds.json"
            session_secret = "S" * 48

            # Reject plaintext HTTP, path/query in base URL, bad Graph API versions, bad IDs.
            base_kw: dict[str, Any] = {
                "api_base_url": "https://127.0.0.1:8443",
                "api_version": "v23.0",
                "phone_number_id": PHONE_NUMBER_ID,
                "business_account_id": WABA_ID,
                "reward_templates": _default_reward_templates(),
                "auth_templates": _default_auth_templates(),
                "credentials": WhatsAppCredentials.model_validate(
                    {
                        "credential_id": "c1",
                        "access_token": SENTINEL_ACCESS_TOKEN,
                        "app_secret": SENTINEL_APP_SECRET,
                    }
                ),
            }
            bad_patches: tuple[dict[str, Any], ...] = (
                {"api_base_url": "http://127.0.0.1:8443"},
                {"api_base_url": "https://graph.facebook.com/v23.0"},
                {"api_base_url": "https://user:pass@graph.facebook.com"},
                {"api_version": "v18.0"},
                {"api_version": "v30.0"},
                {"phone_number_id": "abc12345"},
                {"business_account_id": "123"},
                {"reward_templates": {}, "auth_templates": {}},
                {"reward_templates": {"award_available": {}}},
                {
                    "reward_templates": {
                        "award_available": {
                            "es-UY": {
                                "name": "Bad-Upper-Name",
                                "language_code": "es",
                            }
                        }
                    }
                },
                {
                    "reward_templates": {
                        "award_available": {
                            "es-UY": {
                                "name": "good_name",
                                "language_code": "es-UY",
                            }
                        }
                    }
                },
                {"credentials": None, "credentials_file": None},
                {"credentials_file": creds_path},
            )
            for bad_patch in bad_patches:
                with self.assertRaises(ValidationError, msg=str(bad_patch)):
                    WhatsAppSettings.model_validate({**base_kw, **bad_patch})

            # Reject app_secret == access_token.
            with self.assertRaises(ValidationError):
                WhatsAppCredentials.model_validate(
                    {
                        "credential_id": "c1",
                        "access_token": SENTINEL_ACCESS_TOKEN,
                        "app_secret": SENTINEL_ACCESS_TOKEN,
                    }
                )

            # Reject reusing Settings.secret as access_token or app_secret.
            with self.assertRaises(ValidationError):
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=SecretStr(session_secret),
                    whatsapp=WhatsAppSettings.model_validate(
                        {
                            **base_kw,
                            "credentials": {
                                "credential_id": "c1",
                                "access_token": session_secret,
                                "app_secret": SENTINEL_APP_SECRET,
                            },
                        }
                    ),
                )
            with self.assertRaises(ValidationError):
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=SecretStr(session_secret),
                    whatsapp=WhatsAppSettings.model_validate(
                        {
                            **base_kw,
                            "credentials": {
                                "credential_id": "c1",
                                "access_token": SENTINEL_ACCESS_TOKEN,
                                "app_secret": session_secret,
                            },
                        }
                    ),
                )

            # Reject credentials_file colliding with DB, keyring, photos, or web root.
            web_file = Path(admin.__file__).resolve().parent / "web" / "leak.json"
            for colliding in (db_path, keyring_path, photos_dir / "wa.json", web_file):
                with self.assertRaises(ValidationError, msg=str(colliding)):
                    Settings(
                        database=db_path,
                        origin=ORIGIN,
                        secret=SecretStr(session_secret),
                        private_keyring_file=keyring_path,
                        private_photos_dir=photos_dir,
                        whatsapp=WhatsAppSettings.model_validate(
                            {
                                **{
                                    k: v
                                    for k, v in base_kw.items()
                                    if k != "credentials"
                                },
                                "credentials_file": colliding,
                            }
                        ),
                    )

            # CLI set-whatsapp-credentials writes atomic 0600 file without printing secrets.
            prompts = iter(
                [
                    SENTINEL_ACCESS_TOKEN,
                    SENTINEL_ACCESS_TOKEN,
                    SENTINEL_APP_SECRET,
                    SENTINEL_APP_SECRET,
                ]
            )
            stdout_buf = io.StringIO()
            with (
                patch(
                    "sys.argv",
                    [
                        "admin",
                        "set-whatsapp-credentials",
                        str(creds_path),
                        "--credential-id",
                        "c2",
                        "--with-app-secret",
                    ],
                ),
                patch("getpass.getpass", side_effect=lambda _: next(prompts)),
                patch("sys.stdout", stdout_buf),
            ):
                admin.main()
            cli_out = stdout_buf.getvalue()
            self.assertIn("credential_id c2", cli_out)
            self.assertNotIn(SENTINEL_ACCESS_TOKEN, cli_out)
            self.assertNotIn(SENTINEL_APP_SECRET, cli_out)

            # CLI check-whatsapp-config validates offline without secrets.
            cfg_path = root / "settings.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "database": str(db_path),
                        "origin": ORIGIN,
                        "secret": session_secret,
                        "whatsapp": {
                            "api_base_url": "https://graph.facebook.com",
                            "api_version": "v23.0",
                            "phone_number_id": PHONE_NUMBER_ID,
                            "business_account_id": WABA_ID,
                            "maturity": "locally_tested",
                            "reward_templates": _default_reward_templates(),
                            "auth_templates": _default_auth_templates(),
                            "credentials_file": str(creds_path),
                        },
                    }
                ),
                encoding="utf-8",
            )
            check_buf = io.StringIO()
            with (
                patch("sys.argv", ["admin", "check-whatsapp-config", str(cfg_path)]),
                patch("sys.stdout", check_buf),
            ):
                admin.main()
            check_out = check_buf.getvalue()
            self.assertNotIn(SENTINEL_ACCESS_TOKEN, check_out)
            self.assertNotIn(SENTINEL_APP_SECRET, check_out)
            summary = json.loads(check_out)
            self.assertTrue(summary["configured"])
            self.assertEqual(summary["status"], "blocked")
            self.assertTrue(summary["credentials_readable"])
            self.assertEqual(summary["credential_id"], "c2")
            self.assertTrue(summary["app_secret_configured"])
            self.assertIn(
                "maturity_locally_tested_blocks_non_loopback", summary["warnings"]
            )

            # Verify disabled validate_whatsapp_config output.
            disabled = validate_whatsapp_config(
                Settings(
                    database=db_path,
                    origin=ORIGIN,
                    secret=SecretStr(session_secret),
                )
            )
            self.assertFalse(disabled["configured"])
            self.assertEqual(disabled["status"], "disabled")

            # Verify example templates exist and ship with empty secrets/IDs.
            deploy_dir = Path(admin.__file__).resolve().parent / "deployment"
            wa_ex = json.loads(
                (deploy_dir / "whatsapp.example.json").read_text("utf-8")
            )
            cred_ex = json.loads(
                (deploy_dir / "whatsapp-credentials.example.json").read_text("utf-8")
            )
            self.assertEqual(wa_ex["whatsapp"]["maturity"], "locally_tested")
            self.assertEqual(wa_ex["whatsapp"]["phone_number_id"], "")
            self.assertEqual(wa_ex["whatsapp"]["business_account_id"], "")
            self.assertEqual(cred_ex["access_token"], "")
            self.assertIsNone(cred_ex["app_secret"])

    def test_template_resolution_sanitization_and_portal_url_guard(self) -> None:
        wa = WhatsAppSettings(
            api_base_url="https://127.0.0.1:8443",
            phone_number_id=PHONE_NUMBER_ID,
            business_account_id=WABA_ID,
            reward_templates={
                "award_available": {
                    "es-UY": WhatsAppTemplateSpec(
                        name="reward_avail_es",
                        language_code="es",
                        include_portal_url_param=True,
                    ),
                    "en": WhatsAppTemplateSpec(
                        name="reward_avail_en",
                        language_code="en_US",
                        include_portal_url_param=False,
                    ),
                }
            },
            auth_templates={
                "es": WhatsAppAuthTemplateSpec(
                    name="verify_otp_es",
                    language_code="es",
                    include_copy_code_button=True,
                ),
                "en": WhatsAppAuthTemplateSpec(
                    name="verify_otp_en",
                    language_code="en_US",
                    include_copy_code_button=False,
                ),
            },
            credentials=WhatsAppCredentials.model_validate(
                {"access_token": SENTINEL_ACCESS_TOKEN}
            ),
        )

        # Reject localhost/private portal_url when template requires a portal URL param.
        with self.assertRaises(WhatsAppTemplateError) as err_url:
            build_reward_template_payload(
                _sample_dispatch_message(
                    language="es-UY", portal_url="https://localhost:8766"
                ),
                wa,
            )
        self.assertEqual(str(err_url.exception), "whatsapp_portal_url_required")

        # Accept trusted public HTTPS portal URL and sanitize newlines/tabs/extra spaces.
        payload, spec = build_reward_template_payload(
            _sample_dispatch_message(
                language="es-UY",
                organization_name="Tienda\t Central\n     Norte",
                portal_url="https://portal.example.test",
            ),
            wa,
        )
        self.assertEqual(spec.name, "reward_avail_es")
        self.assertEqual(payload["to"], SENTINEL_PHONE_DIGITS)
        self.assertEqual(payload["type"], "template")
        tpl = payload["template"]
        assert isinstance(tpl, dict)
        self.assertEqual(tpl["name"], "reward_avail_es")
        self.assertEqual(tpl["language"], {"code": "es"})
        comps = tpl["components"]
        assert isinstance(comps, list)
        self.assertEqual(
            comps[0]["parameters"],
            [
                {"type": "text", "text": "Tienda Central Norte"},
                {"type": "text", "text": "https://portal.example.test"},
            ],
        )

        # Unconfigured purpose fails closed with whatsapp_template_not_configured.
        with self.assertRaises(WhatsAppTemplateError) as err_missing:
            build_reward_template_payload(
                _sample_dispatch_message(purpose="final_rank_no_prize"), wa
            )
        self.assertEqual(str(err_missing.exception), "whatsapp_template_not_configured")

        # Auth OTP payload resolves es-UY -> es with copy-code URL button and en without.
        otp_es, _ = build_auth_template_payload(
            VerificationDelivery(
                challenge_id="1" * 32,
                organization_id="2" * 32,
                branch_id="3" * 32,
                destination_type="phone",
                delivery_channel="whatsapp",
                destination="+59891234567",
                code="654321",
                language="es-UY",
                expires_ts=int(time.time()) + 900,
            ),
            wa,
        )
        otp_tpl = otp_es["template"]
        assert isinstance(otp_tpl, dict)
        self.assertEqual(otp_tpl["name"], "verify_otp_es")
        self.assertEqual(len(otp_tpl["components"]), 2)
        self.assertEqual(otp_tpl["components"][1]["type"], "button")
        self.assertEqual(otp_tpl["components"][1]["sub_type"], "url")

        otp_en, _ = build_auth_template_payload(
            VerificationDelivery(
                challenge_id="1" * 32,
                organization_id="2" * 32,
                branch_id="3" * 32,
                destination_type="phone",
                delivery_channel="whatsapp",
                destination="+14155550199",
                code="123456",
                language="en",
                expires_ts=int(time.time()) + 900,
            ),
            wa,
        )
        otp_en_tpl = otp_en["template"]
        assert isinstance(otp_en_tpl, dict)
        self.assertEqual(otp_en_tpl["name"], "verify_otp_en")
        self.assertEqual(len(otp_en_tpl["components"]), 1)


class TestWhatsAppTransportContracts(unittest.TestCase):
    """Test real HTTPS TLS loopback Meta Cloud API transport and error matrix."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ca_path, cert_path, key_path, self.wrong_ca_path = _generate_loopback_pki(
            self.root
        )
        self.server = LocalHttpsWhatsAppServer(cert_path, key_path)
        self.server.start()
        self.creds_path = self.root / "wa-creds.json"
        write_whatsapp_credentials_file(
            self.creds_path,
            SENTINEL_ACCESS_TOKEN,
            app_secret=SENTINEL_APP_SECRET,
            credential_id="c1",
        )

    def tearDown(self) -> None:
        self.server.stop()
        self._tmp.cleanup()

    def _wa_settings(self, **overrides: Any) -> WhatsAppSettings:
        params: dict[str, Any] = {
            "provider_name": "whatsapp",
            "maturity": "locally_tested",
            "api_base_url": self.server.base_url,
            "api_version": "v23.0",
            "phone_number_id": PHONE_NUMBER_ID,
            "business_account_id": WABA_ID,
            "reward_templates": _default_reward_templates(),
            "auth_templates": _default_auth_templates(),
            "ca_file": self.ca_path,
            "credentials_file": self.creds_path,
            "timeout_seconds": 3,
        }
        params.update(overrides)
        return WhatsAppSettings.model_validate(params)

    def test_tls_verification_maturity_rehearsal_and_no_redirects(self) -> None:
        # 1. Untrusted CA fails closed before transmitting Bearer token.
        bad_ca = WhatsAppNoticeTransport(self._wa_settings(ca_file=self.wrong_ca_path))
        res_tls = bad_ca.send(_sample_dispatch_message())
        self.assertEqual(res_tls.outcome, "transient_failed")
        self.assertEqual(res_tls.reason, "whatsapp_tls_cert_failed")
        self.assertEqual(len(self.server.requests), 0)

        # 2. Maturity gates: implemented blocks all; locally_tested blocks external hosts.
        impl = WhatsAppNoticeTransport(self._wa_settings(maturity="implemented"))
        res_impl = impl.send(_sample_dispatch_message())
        self.assertEqual(res_impl.outcome, "permanent_rejected")
        self.assertEqual(res_impl.reason, "channel_not_tested")

        ext = WhatsAppNoticeTransport(
            self._wa_settings(
                api_base_url="https://graph.facebook.com", maturity="locally_tested"
            )
        )
        res_ext = ext.send(_sample_dispatch_message())
        self.assertEqual(res_ext.outcome, "permanent_rejected")
        self.assertEqual(res_ext.reason, "live_egress_not_certified")

        # 3. Rehearsal guard refuses rehearsal messages.
        transport = WhatsAppNoticeTransport(self._wa_settings())
        res_reh = transport.send(_sample_dispatch_message(rehearsal=True))
        self.assertEqual(res_reh.outcome, "permanent_rejected")
        self.assertEqual(res_reh.reason, "rehearsal_guard")

        # 4. Redirects (302) are rejected rather than followed (prevents Bearer token leak).
        self.server.scripted.append(
            ScriptedWaAction(
                status=302,
                json_body={},
                headers={"Location": "https://evil.example/steal-bearer"},
            )
        )
        res_redir = transport.send(_sample_dispatch_message())
        self.assertEqual(res_redir.outcome, "transient_failed")
        self.assertEqual(res_redir.reason, "whatsapp_redirect_rejected")
        self.assertEqual(res_redir.http_status, 302)

    def test_cloud_api_send_rotation_error_matrix_and_log_hygiene(self) -> None:
        self.server.expected_token = SENTINEL_ACCESS_TOKEN
        transport = WhatsAppNoticeTransport(self._wa_settings())

        # 1. Accepted send maps to provider_accepted (never delivery_confirmed).
        res_ok = transport.send(_sample_dispatch_message())
        self.assertEqual(res_ok.outcome, "provider_accepted")
        self.assertEqual(res_ok.reason, "whatsapp_accepted")
        self.assertEqual(res_ok.http_status, 200)
        assert res_ok.provider_ref is not None
        self.assertTrue(res_ok.provider_ref.startswith("wamid."))
        self.assertTrue(res_ok.provider_ref.endswith("=="))
        req = self.server.requests[-1]
        self.assertEqual(req.path, f"/v23.0/{PHONE_NUMBER_ID}/messages")
        assert req.json_body is not None
        self.assertEqual(req.json_body["messaging_product"], "whatsapp")
        self.assertEqual(req.json_body["to"], SENTINEL_PHONE_DIGITS)
        self.assertEqual(req.json_body["type"], "template")
        self.assertEqual(
            req.json_body["template"]["name"], "reward_available_neutral_es"
        )

        # 2. held_for_quality_assessment maps to provider_accepted with distinct reason.
        self.server.scripted.append(
            ScriptedWaAction(
                status=200,
                json_body={
                    "messaging_product": "whatsapp",
                    "messages": [
                        {
                            "id": "wamid.HBgLQUALITY9988776655==",
                            "message_status": "held_for_quality_assessment",
                        }
                    ],
                },
            )
        )
        res_held = transport.send(_sample_dispatch_message())
        self.assertEqual(res_held.outcome, "provider_accepted")
        self.assertEqual(res_held.reason, "whatsapp_held_for_quality")

        # 3. Live token rotation without recreating transport.
        rotated_token = "EAAGRotatedSystemUserToken-778899001122334455"
        write_whatsapp_credentials_file(
            self.creds_path,
            rotated_token,
            app_secret=SENTINEL_APP_SECRET,
            credential_id="c2",
        )
        self.server.expected_token = rotated_token
        res_rot = transport.send(_sample_dispatch_message(language="en"))
        self.assertEqual(res_rot.outcome, "provider_accepted")
        rot_body = self.server.requests[-1].json_body
        assert rot_body is not None
        self.assertEqual(
            rot_body["template"]["name"],
            "reward_available_neutral_en",
        )

        # 4. Meta Graph API error matrix & zero raw-message PII leakage.
        self.server.scripted.extend(
            [
                ScriptedWaAction(
                    status=400,
                    json_body={
                        "error": {
                            "code": 131050,
                            "message": f"User {SENTINEL_PHONE} opted out of marketing messages",
                        }
                    },
                ),
                ScriptedWaAction(
                    status=400,
                    json_body={
                        "error": {
                            "code": 131026,
                            "message": f"Message undeliverable to {SENTINEL_PHONE}",
                        }
                    },
                ),
                ScriptedWaAction(
                    status=400,
                    json_body={"error": {"code": 132000, "message": "Param mismatch"}},
                ),
                ScriptedWaAction(
                    status=404,
                    json_body={"error": {"code": 132001, "message": "Not found"}},
                ),
                ScriptedWaAction(
                    status=400,
                    json_body={"error": {"code": 132016, "message": "Disabled"}},
                ),
                ScriptedWaAction(
                    status=400,
                    json_body={"error": {"code": 131030, "message": "Not allowed"}},
                ),
                ScriptedWaAction(
                    status=429,
                    json_body={"error": {"code": 130429, "message": "Rate limit"}},
                    headers={"Retry-After": "45"},
                ),
                ScriptedWaAction(
                    status=400,
                    json_body={"error": {"code": 131049, "message": "Ecosystem cap"}},
                ),
                ScriptedWaAction(
                    status=400,
                    json_body={"error": {"code": 132015, "message": "Paused"}},
                ),
                ScriptedWaAction(
                    status=401,
                    json_body={"error": {"code": 190, "message": "Token expired"}},
                ),
                ScriptedWaAction(
                    status=503,
                    json_body={"error": {"code": 131016, "message": "Temp down"}},
                ),
                ScriptedWaAction(drop_after_read=True),
                ScriptedWaAction(
                    status=200,
                    json_body={"messaging_product": "whatsapp", "messages": []},
                ),
            ]
        )

        with self.assertLogs(reward_whatsapp.logger, level=logging.WARNING) as logs:
            r_opt = transport.send(_sample_dispatch_message())
            r_undeliv = transport.send(_sample_dispatch_message())
            r_132000 = transport.send(_sample_dispatch_message())
            r_132001 = transport.send(_sample_dispatch_message())
            r_132016 = transport.send(_sample_dispatch_message())
            r_131030 = transport.send(_sample_dispatch_message())
            r_429 = transport.send(_sample_dispatch_message())
            r_131049 = transport.send(_sample_dispatch_message())
            r_132015 = transport.send(_sample_dispatch_message())
            r_190 = transport.send(_sample_dispatch_message())
            r_503 = transport.send(_sample_dispatch_message())
            r_drop = transport.send(_sample_dispatch_message())
            r_bad200 = transport.send(_sample_dispatch_message())

        self.assertEqual(r_opt.outcome, "permanent_rejected")
        self.assertEqual(r_opt.reason, "whatsapp_recipient_opted_out")
        self.assertEqual(
            r_opt.record_provider_suppression, ("provider_opt_out", "whatsapp_stop")
        )

        self.assertEqual(r_undeliv.outcome, "permanent_rejected")
        self.assertEqual(r_undeliv.reason, "whatsapp_undeliverable")
        self.assertIsNone(r_undeliv.record_provider_suppression)

        # With trust_provider_undeliverable=True, 131026 records provider_hard_bounce.
        strict_transport = WhatsAppNoticeTransport(
            self._wa_settings(trust_provider_undeliverable=True)
        )
        self.server.scripted.append(
            ScriptedWaAction(
                status=400, json_body={"error": {"code": 131026, "message": "Undeliv"}}
            )
        )
        r_undeliv_strict = strict_transport.send(_sample_dispatch_message())
        self.assertEqual(
            r_undeliv_strict.record_provider_suppression,
            ("provider_hard_bounce", "hard_bounce"),
        )

        self.assertEqual(r_132000.outcome, "permanent_rejected")
        self.assertEqual(r_132000.reason, "wa_template_param_mismatch")
        self.assertEqual(r_132001.outcome, "permanent_rejected")
        self.assertEqual(r_132001.reason, "wa_template_not_found")
        self.assertEqual(r_132016.outcome, "permanent_rejected")
        self.assertEqual(r_132016.reason, "wa_template_disabled")
        self.assertEqual(r_131030.outcome, "permanent_rejected")
        self.assertEqual(r_131030.reason, "whatsapp_test_allowlist")

        self.assertEqual(r_429.outcome, "transient_failed")
        self.assertEqual(r_429.reason, "wa_rate_limit_130429")
        self.assertEqual(r_429.retry_after_seconds, 45)
        self.assertEqual(r_131049.outcome, "transient_failed")
        self.assertEqual(r_131049.reason, "wa_ecosystem_limit")
        self.assertGreaterEqual(r_131049.retry_after_seconds or 0, 3600)
        self.assertEqual(r_132015.outcome, "transient_failed")
        self.assertEqual(r_132015.reason, "wa_template_paused")
        self.assertGreaterEqual(r_132015.retry_after_seconds or 0, 3600)
        self.assertEqual(r_190.outcome, "transient_failed")
        self.assertEqual(r_190.reason, "whatsapp_auth_failed")
        self.assertEqual(r_503.outcome, "transient_failed")
        self.assertEqual(r_503.reason, "wa_131016")

        # Post-send drop and missing wamid on HTTP 200 -> unknown_outcome.
        self.assertEqual(r_drop.outcome, "unknown_outcome")
        self.assertEqual(r_drop.reason, "whatsapp_response_lost")
        self.assertEqual(r_bad200.outcome, "unknown_outcome")
        self.assertEqual(r_bad200.reason, "whatsapp_missing_message_id")

        # reconcile() returns None honestly (Meta Cloud API has no outbound status GET).
        self.assertIsNone(
            transport.reconcile(
                organization_id="o" * 32,
                channel="whatsapp",
                idempotency_key="k",
                provider_ref=res_ok.provider_ref,
            )
        )

        # Log hygiene: never leak phone numbers or access tokens.
        combined_logs = "\n".join(logs.output)
        self.assertNotIn(SENTINEL_PHONE, combined_logs)
        self.assertNotIn(SENTINEL_PHONE_DIGITS, combined_logs)
        self.assertNotIn(SENTINEL_ACCESS_TOKEN, combined_logs)
        self.assertNotIn(rotated_token, combined_logs)

        # Missing credentials file fails closed cleanly.
        self.creds_path.unlink()
        res_missing = transport.send(_sample_dispatch_message())
        self.assertEqual(res_missing.outcome, "transient_failed")
        self.assertEqual(res_missing.reason, "whatsapp_credentials_unavailable")


class TestWhatsAppEndToEnd(PortalFixture):
    """End-to-end WhatsApp Cloud API, permission isolation, webhook, OTP, and offline tests."""

    def setUp(self) -> None:
        super().setUp()
        self._wa_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._wa_tmp.cleanup)
        self.wa_root = Path(self._wa_tmp.name)
        self.ca_path, cert_path, key_path, _ = _generate_loopback_pki(self.wa_root)
        self.wa_server = LocalHttpsWhatsAppServer(cert_path, key_path)
        self.wa_server.expected_token = SENTINEL_ACCESS_TOKEN
        self.wa_server.start()
        self.addCleanup(self.wa_server.stop)
        self.creds_path = self.wa_root / "wa-creds.json"
        write_whatsapp_credentials_file(
            self.creds_path,
            SENTINEL_ACCESS_TOKEN,
            app_secret=SENTINEL_APP_SECRET,
            credential_id="c1",
        )
        self.keyring = _make_keyring("k1")
        self.deliveries: list[VerificationDelivery] = []
        self._campaign_id: str | None = None
        self._closed_ts: int | None = None
        self._configure_whatsapp(self._wa_settings())

    def _wa_settings(self, **overrides: Any) -> WhatsAppSettings:
        params: dict[str, Any] = {
            "provider_name": "whatsapp",
            "maturity": "locally_tested",
            "api_base_url": self.wa_server.base_url,
            "api_version": "v23.0",
            "phone_number_id": PHONE_NUMBER_ID,
            "business_account_id": WABA_ID,
            "reward_templates": _default_reward_templates(),
            "auth_templates": _default_auth_templates(),
            "ca_file": self.ca_path,
            "credentials_file": self.creds_path,
            "timeout_seconds": 3,
        }
        params.update(overrides)
        return WhatsAppSettings.model_validate(params)

    def _configure_whatsapp(self, wa: WhatsAppSettings) -> None:
        self.config = self.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring=self.keyring,
                whatsapp=wa,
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

    def _seed_available_whatsapp_notice(
        self,
        *,
        include_sms_consent: bool = False,
        include_email_fallback: bool = False,
        delivery_strategy: str = "preferred_with_fallback",
    ) -> tuple[TestClient, str, str, str]:
        self.prepare()
        client, cust_id = self._new_portal_member("55" * 8, "Valeria")
        self._pcall(
            client,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Valeria",
            phone=SENTINEL_PHONE,
            whatsapp_available=True,
            email=SENTINEL_EMAIL if include_email_fallback else None,
            timezone="America/Montevideo",
            preferred_channel="whatsapp",
        )
        self.deliveries.clear()
        req_p = self._pcall(
            client,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="whatsapp",
        )
        self._pcall(
            client,
            "contact_verify_confirm",
            challenge_id=req_p["challenge_id"],
            code=self.deliveries[-1].code,
        )
        consent_channels: list[str] = ["whatsapp"]
        if include_sms_consent:
            consent_channels.append("sms")
        if include_email_fallback:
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

        pol = self._notice_read("policy")["policy"]
        self._notice_write(
            "configure_policy",
            version=pol["version"],
            dispatcher_enabled=True,
            paused=False,
            rehearsal=False,
            whatsapp_enabled=True,
            sms_enabled=include_sms_consent,
            email_enabled=include_email_fallback,
            quiet_start_hour=0,
            quiet_end_hour=0,
        )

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

    def test_whatsapp_permission_isolation_from_sms_verification_and_consent(
        self,
    ) -> None:
        self.prepare()
        client, cust_id = self._new_portal_member("11" * 8, "Mateo")
        # Save phone with whatsapp_available=False and verify via SMS.
        self._pcall(
            client,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Mateo",
            phone=SENTINEL_PHONE,
            whatsapp_available=False,
            timezone="America/Montevideo",
            preferred_channel="sms",
        )
        req_sms = self._pcall(
            client,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="sms",
        )
        self._pcall(
            client,
            "contact_verify_confirm",
            challenge_id=req_sms["challenge_id"],
            code=self.deliveries[-1].code,
        )
        # Grant SMS consent only -> WhatsApp MUST remain blocked (whatsapp_unavailable).
        self._pcall(
            client,
            "contact_consent_set",
            password=PASSWORD,
            decisions=[
                {
                    "purpose": "award_available",
                    "channel": "sms",
                    "granted": True,
                    "notice_version": contact_preferences.NOTICE_VERSIONS[
                        "award_available"
                    ],
                    "expected_version": 0,
                }
            ],
        )
        with self.db.transaction() as conn:
            sms_dec = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "sms",
            )
            wa_dec = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "whatsapp",
            )
        self.assertTrue(sms_dec.eligible)
        self.assertFalse(wa_dec.eligible)
        self.assertEqual(wa_dec.reason, "whatsapp_unavailable")

        # Turning on whatsapp_available=True STILL requires explicit WhatsApp consent.
        self._pcall(
            client,
            "private_update",
            password=PASSWORD,
            version=1,
            greeting_name="Mateo",
            phone=SENTINEL_PHONE,
            whatsapp_available=True,
            timezone="America/Montevideo",
            preferred_channel="whatsapp",
        )
        with self.db.transaction() as conn:
            wa_dec2 = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "whatsapp",
            )
        self.assertFalse(wa_dec2.eligible)
        self.assertEqual(wa_dec2.reason, "consent_missing")

    def test_e2e_api_wiring_webhooks_read_receipts_and_zero_pii(self) -> None:
        _, _, notice_id, inst_id = self._seed_available_whatsapp_notice()

        # Verify api.create_app auto-wires WhatsAppNoticeTransport from Settings.whatsapp.
        metrics = self._notice_read("metrics")
        wa_ch = metrics["channels"]["whatsapp"]
        self.assertTrue(wa_ch["configured"])
        self.assertTrue(wa_ch["enabled"])
        self.assertEqual(wa_ch["maturity"], "locally_tested")
        self.assertEqual(wa_ch["adapter"], "whatsapp")

        # Dispatch via API -> reaches local TLS Meta Cloud API and stores full wamid (with '=').
        det_before = self._notice_read("detail", notice_id=notice_id)
        dispatch_res = self._notice_write(
            "dispatch_now", notice_id=notice_id, version=det_before["version"]
        )
        self.assertEqual(dispatch_res["state"], "provider_accepted")

        det_after = self._notice_read("detail", notice_id=notice_id)
        wa_disp = det_after["dispatches"][0]
        wamid = str(wa_disp["provider_ref"])
        self.assertTrue(wamid.startswith("wamid."))
        self.assertTrue(wamid.endswith("=="))
        self.assertEqual(wa_disp["state"], "provider_accepted")

        now_ts = int(time.time())

        def _status_payload(
            status_val: str,
            *,
            ts_val: int = now_ts,
            waba: str = WABA_ID,
            phone_id: str = PHONE_NUMBER_ID,
            errors: list[dict[str, Any]] | None = None,
        ) -> bytes:
            st: dict[str, Any] = {
                "id": wamid,
                "status": status_val,
                "timestamp": str(ts_val),
                "recipient_id": SENTINEL_PHONE_DIGITS,
            }
            if errors is not None:
                st["errors"] = errors
            return json.dumps(
                {
                    "object": "whatsapp_business_account",
                    "entry": [
                        {
                            "id": waba,
                            "changes": [
                                {
                                    "field": "messages",
                                    "value": {
                                        "messaging_product": "whatsapp",
                                        "metadata": {
                                            "display_phone_number": "15550783881",
                                            "phone_number_id": phone_id,
                                        },
                                        "statuses": [st],
                                    },
                                }
                            ],
                        }
                    ],
                }
            ).encode("utf-8")

        with self.db.transaction(write=True) as conn:
            # 1. sent webhook is idempotent no-op when already provider_accepted.
            sent_raw = _status_payload("sent")
            res_sent = apply_verified_whatsapp_webhook_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_body=sent_raw,
                signature_header=_sign_meta_webhook(sent_raw, SENTINEL_APP_SECRET),
                now_ts=now_ts,
            )
            self.assertFalse(res_sent["statuses"][0]["applied"])
            self.assertEqual(res_sent["statuses"][0]["reason"], "duplicate_callback")

            # 2. delivered webhook transitions dispatch to delivery_confirmed.
            deliv_raw = _status_payload("delivered")
            res_deliv = apply_verified_whatsapp_webhook_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_body=deliv_raw,
                signature_header=_sign_meta_webhook(deliv_raw, SENTINEL_APP_SECRET),
                now_ts=now_ts,
            )
            self.assertTrue(res_deliv["statuses"][0]["applied"])
            self.assertEqual(res_deliv["statuses"][0]["state"], "delivery_confirmed")

            # 3. read webhook records a single verified provider_read signal; duplicate ignored.
            read_raw = _status_payload("read")
            res_read1 = apply_verified_whatsapp_webhook_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_body=read_raw,
                signature_header=_sign_meta_webhook(read_raw, SENTINEL_APP_SECRET),
                now_ts=now_ts,
            )
            self.assertTrue(res_read1["statuses"][0]["applied"])
            self.assertTrue(res_read1["statuses"][0]["read_recorded"])

            res_read2 = apply_verified_whatsapp_webhook_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_body=read_raw,
                signature_header=_sign_meta_webhook(read_raw, SENTINEL_APP_SECRET),
                now_ts=now_ts,
            )
            self.assertFalse(res_read2["statuses"][0]["applied"])
            self.assertEqual(res_read2["statuses"][0]["reason"], "duplicate_callback")

            # 4. Out-of-order failed webhook after delivered is ignored safely.
            fail_raw = _status_payload(
                "failed", errors=[{"code": 131026, "title": "Undeliverable"}]
            )
            res_fail = apply_verified_whatsapp_webhook_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_body=fail_raw,
                signature_header=_sign_meta_webhook(fail_raw, SENTINEL_APP_SECRET),
                now_ts=now_ts,
            )
            self.assertFalse(res_fail["statuses"][0]["applied"])
            self.assertEqual(res_fail["statuses"][0]["reason"], "out_of_order")

            # 5. Security guards: bad signature, wrong WABA, wrong phone_id, wrong inst, stale ts.
            self.assertFalse(
                verify_whatsapp_webhook_signature(
                    deliv_raw, "sha256=" + "0" * 64, SENTINEL_APP_SECRET
                )
            )
            with self.assertRaises(Refusal) as err_sig:
                apply_verified_whatsapp_webhook_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id=inst_id,
                    raw_body=deliv_raw,
                    signature_header="sha256=" + "0" * 64,
                    now_ts=now_ts,
                )
            self.assertEqual(err_sig.exception.code, "invalid_signature")

            bad_waba_raw = _status_payload("delivered", waba="999999999999999")
            with self.assertRaises(Refusal) as err_waba:
                apply_verified_whatsapp_webhook_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id=inst_id,
                    raw_body=bad_waba_raw,
                    signature_header=_sign_meta_webhook(
                        bad_waba_raw, SENTINEL_APP_SECRET
                    ),
                    now_ts=now_ts,
                )
            self.assertEqual(err_waba.exception.code, "account_mismatch")

            bad_pid_raw = _status_payload("delivered", phone_id="111111111111111")
            with self.assertRaises(Refusal) as err_pid:
                apply_verified_whatsapp_webhook_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id=inst_id,
                    raw_body=bad_pid_raw,
                    signature_header=_sign_meta_webhook(
                        bad_pid_raw, SENTINEL_APP_SECRET
                    ),
                    now_ts=now_ts,
                )
            self.assertEqual(err_pid.exception.code, "account_mismatch")

            with self.assertRaises(Refusal) as err_inst:
                apply_verified_whatsapp_webhook_in_tx(
                    conn,
                    self.config,
                    organization_id=self.org,
                    installation_id="f" * 32,
                    raw_body=deliv_raw,
                    signature_header=_sign_meta_webhook(deliv_raw, SENTINEL_APP_SECRET),
                    now_ts=now_ts,
                )
            self.assertEqual(err_inst.exception.code, "installation_mismatch")

            stale_raw = _status_payload("delivered", ts_val=now_ts - 600)
            res_stale = apply_verified_whatsapp_webhook_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_body=stale_raw,
                signature_header=_sign_meta_webhook(stale_raw, SENTINEL_APP_SECRET),
                now_ts=now_ts,
            )
            self.assertFalse(res_stale["statuses"][0]["applied"])
            self.assertEqual(res_stale["statuses"][0]["reason"], "stale_callback")

        # 6. Zero PII/secrets persisted anywhere in SQLite database bytes.
        raw_db = self.config.database.read_bytes()
        for forbidden in (
            SENTINEL_PHONE.encode("utf-8"),
            SENTINEL_PHONE_DIGITS.encode("utf-8"),
            SENTINEL_ACCESS_TOKEN.encode("utf-8"),
            SENTINEL_APP_SECRET.encode("utf-8"),
        ):
            self.assertNotIn(forbidden, raw_db)

    def test_opt_out_131050_suppresses_whatsapp_and_triggers_authorized_fallback(
        self,
    ) -> None:
        _, cust_id, notice_id, _ = self._seed_available_whatsapp_notice(
            include_sms_consent=True,
            include_email_fallback=True,
            delivery_strategy="preferred_with_fallback",
        )
        self.wa_server.scripted.append(
            ScriptedWaAction(
                status=400,
                json_body={
                    "error": {
                        "code": 131050,
                        "message": f"Opted out {SENTINEL_PHONE}",
                    }
                },
            )
        )
        sms_fallback = FakeTransport(name="sms_fallback")
        email_fallback = FakeTransport(name="email_fallback")
        wa_transport = reward_whatsapp.whatsapp_transport_from_settings(self.config)
        assert wa_transport is not None
        transports: dict[ExternalChannel, NoticeTransport] = {
            "whatsapp": wa_transport,
            "sms": sms_fallback,
            "email": email_fallback,
        }
        service = Service(self.config)
        assert self._closed_ts is not None
        closed_ts = self._closed_ts

        # Tick 1: WhatsApp rejected with 131050 -> whatsapp_stop recorded + SMS fallback queued.
        self.assertEqual(
            reward_notices.dispatch_batch(
                service, transports=transports, now_fn=lambda: closed_ts + 5
            ),
            1,
        )
        det2 = self._notice_read("detail", notice_id=notice_id)
        by_ch = {d["channel"]: d for d in det2["dispatches"]}
        self.assertEqual(by_ch["whatsapp"]["state"], "permanent_rejected")
        self.assertEqual(
            by_ch["whatsapp"]["last_reason"], "whatsapp_recipient_opted_out"
        )
        self.assertIn("sms", by_ch)
        self.assertEqual(by_ch["sms"]["state"], "queued")

        # Tick 2: Authorized fallback (SMS) executes cleanly; WhatsApp stays suppressed while SMS/email stay eligible.
        self.assertEqual(
            reward_notices.dispatch_batch(
                service, transports=transports, now_fn=lambda: closed_ts + 10
            ),
            1,
        )
        self.assertEqual(len(sms_fallback.sent), 1)
        with self.db.transaction() as conn:
            wa_elig = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "whatsapp",
            )
            sms_elig = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "sms",
            )
            email_elig = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "email",
            )
        self.assertFalse(wa_elig.eligible)
        self.assertEqual(wa_elig.reason, "provider_suppressed")
        self.assertTrue(sms_elig.eligible)
        self.assertTrue(email_elig.eligible)

    def test_verified_inbound_stop_button_and_start_without_auto_consent(self) -> None:
        client, cust_id, notice_id, inst_id = self._seed_available_whatsapp_notice(
            include_sms_consent=True,
        )
        now_ts = int(time.time())

        # Inbound signed interactive button_reply STOP + regular ignored text message.
        stop_payload = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": WABA_ID,
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "messaging_product": "whatsapp",
                                    "metadata": {
                                        "display_phone_number": "15550783881",
                                        "phone_number_id": PHONE_NUMBER_ID,
                                    },
                                    "contacts": [
                                        {
                                            "profile": {"name": "Valeria Private"},
                                            "wa_id": SENTINEL_PHONE_DIGITS,
                                        }
                                    ],
                                    "messages": [
                                        {
                                            "from": SENTINEL_PHONE_DIGITS,
                                            "id": "wamid.HBgLINBOUNDIGNORE0001==",
                                            "timestamp": str(now_ts),
                                            "type": "text",
                                            "text": {"body": "Muchas gracias!"},
                                        },
                                        {
                                            "from": SENTINEL_PHONE_DIGITS,
                                            "id": "wamid.HBgLINBOUNDSTOP000002==",
                                            "timestamp": str(now_ts),
                                            "type": "interactive",
                                            "interactive": {
                                                "type": "button_reply",
                                                "button_reply": {
                                                    "id": "STOP_NOTICES",
                                                    "title": "BAJA",
                                                },
                                            },
                                        },
                                    ],
                                },
                            }
                        ],
                    }
                ],
            }
        ).encode("utf-8")

        with self.db.transaction(write=True) as conn:
            res_stop = apply_verified_whatsapp_webhook_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_body=stop_payload,
                signature_header=_sign_meta_webhook(stop_payload, SENTINEL_APP_SECRET),
                now_ts=now_ts,
            )
        self.assertEqual(res_stop["ignored_messages"], 1)
        self.assertEqual(len(res_stop["opt_outs"]), 1)
        self.assertEqual(res_stop["opt_outs"][0]["action"], "stop")
        self.assertEqual(res_stop["opt_outs"][0]["matched_customers"], 1)
        self.assertEqual(res_stop["opt_outs"][0]["revoked_consents"], 1)
        self.assertEqual(res_stop["opt_outs"][0]["cancelled_dispatches"], 1)

        # Queued WhatsApp dispatch was cancelled; award & portal inbox stay intact; SMS unaffected!
        det_after = self._notice_read("detail", notice_id=notice_id)
        self.assertEqual(det_after["dispatches"][0]["state"], "cancelled")
        self.assertEqual(det_after["award_state"], "available")
        inbox = self._pcall(client, "reward_notices_list")
        self.assertEqual(len(inbox["items"]), 1)

        with self.db.transaction() as conn:
            wa_blocked = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "whatsapp",
            )
            sms_still_ok = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "sms",
            )
        self.assertFalse(wa_blocked.eligible)
        self.assertEqual(wa_blocked.reason, "provider_suppressed")
        self.assertTrue(sms_still_ok.eligible)

        # Signed START webhook lifts ONLY provider suppression; NEVER auto-grants consent!
        start_payload = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": WABA_ID,
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "messaging_product": "whatsapp",
                                    "metadata": {
                                        "display_phone_number": "15550783881",
                                        "phone_number_id": PHONE_NUMBER_ID,
                                    },
                                    "messages": [
                                        {
                                            "from": SENTINEL_PHONE_DIGITS,
                                            "id": "wamid.HBgLINBOUNDSTART00003==",
                                            "timestamp": str(now_ts),
                                            "type": "text",
                                            "text": {"body": "START"},
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
            }
        ).encode("utf-8")

        with self.db.transaction(write=True) as conn:
            res_start = apply_verified_whatsapp_webhook_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_body=start_payload,
                signature_header=_sign_meta_webhook(start_payload, SENTINEL_APP_SECRET),
                now_ts=now_ts,
            )
            wa_after_start = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "whatsapp",
            )
        self.assertEqual(res_start["opt_outs"][0]["action"], "start")
        self.assertEqual(res_start["opt_outs"][0]["lifted_suppressions"], 1)
        self.assertFalse(res_start["opt_outs"][0]["consent_auto_granted"])
        self.assertFalse(wa_after_start.eligible)
        self.assertEqual(wa_after_start.reason, "consent_revoked")

    def test_async_webhook_131050_fallback_template_button_stop_and_missing_app_secret(
        self,
    ) -> None:
        _, cust_id, notice_id, inst_id = self._seed_available_whatsapp_notice(
            include_sms_consent=True,
            delivery_strategy="preferred_with_fallback",
        )
        # Send succeeds with HTTP 200 accepted -> provider_accepted.
        det = self._notice_read("detail", notice_id=notice_id)
        self._notice_write("dispatch_now", notice_id=notice_id, version=det["version"])
        det_sent = self._notice_read("detail", notice_id=notice_id)
        wamid = str(det_sent["dispatches"][0]["provider_ref"])
        now_ts = int(time.time())

        # Credentials without app_secret fail closed on webhook verification.
        no_secret_creds = self.wa_root / "wa-creds-no-app-secret.json"
        write_whatsapp_credentials_file(
            no_secret_creds, SENTINEL_ACCESS_TOKEN, app_secret=None, credential_id="c9"
        )
        cfg_no_secret = self.config.model_copy(
            update={"whatsapp": self._wa_settings(credentials_file=no_secret_creds)}
        )
        async_fail_raw = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": WABA_ID,
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "messaging_product": "whatsapp",
                                    "metadata": {
                                        "display_phone_number": "15550783881",
                                        "phone_number_id": PHONE_NUMBER_ID,
                                    },
                                    "statuses": [
                                        {
                                            "id": wamid,
                                            "status": "failed",
                                            "timestamp": str(now_ts),
                                            "errors": [
                                                {
                                                    "code": 131050,
                                                    "title": "User opted out",
                                                }
                                            ],
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
            }
        ).encode("utf-8")

        with self.db.transaction(write=True) as conn:
            with self.assertRaises(Refusal) as err_no_sec:
                apply_verified_whatsapp_webhook_in_tx(
                    conn,
                    cfg_no_secret,
                    organization_id=self.org,
                    installation_id=inst_id,
                    raw_body=async_fail_raw,
                    signature_header=_sign_meta_webhook(
                        async_fail_raw, SENTINEL_APP_SECRET
                    ),
                    now_ts=now_ts,
                )
            self.assertEqual(
                err_no_sec.exception.code, "whatsapp_credentials_unavailable"
            )

            # Verified async 131050 failure -> permanent_rejected, whatsapp_stop, SMS fallback queued.
            res_fail = apply_verified_whatsapp_webhook_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_body=async_fail_raw,
                signature_header=_sign_meta_webhook(
                    async_fail_raw, SENTINEL_APP_SECRET
                ),
                now_ts=now_ts,
            )
            self.assertTrue(res_fail["statuses"][0]["applied"])
            self.assertEqual(res_fail["statuses"][0]["state"], "permanent_rejected")

            # Template quick-reply button (type="button") STOP also parses and applies cleanly.
            tpl_btn_raw = json.dumps(
                {
                    "object": "whatsapp_business_account",
                    "entry": [
                        {
                            "id": WABA_ID,
                            "changes": [
                                {
                                    "field": "messages",
                                    "value": {
                                        "messaging_product": "whatsapp",
                                        "metadata": {
                                            "display_phone_number": "15550783881",
                                            "phone_number_id": PHONE_NUMBER_ID,
                                        },
                                        "messages": [
                                            {
                                                "from": SENTINEL_PHONE_DIGITS,
                                                "id": "wamid.HBgLTPLBTNSTOP00001==",
                                                "timestamp": str(now_ts),
                                                "type": "button",
                                                "button": {
                                                    "payload": "STOP_PROMOTIONS",
                                                    "text": "No recibir mas",
                                                },
                                            }
                                        ],
                                    },
                                }
                            ],
                        }
                    ],
                }
            ).encode("utf-8")
            res_btn = apply_verified_whatsapp_webhook_in_tx(
                conn,
                self.config,
                organization_id=self.org,
                installation_id=inst_id,
                raw_body=tpl_btn_raw,
                signature_header=_sign_meta_webhook(tpl_btn_raw, SENTINEL_APP_SECRET),
                now_ts=now_ts,
            )
            self.assertEqual(res_btn["opt_outs"][0]["action"], "stop")

            wa_elig = contact_preferences.channel_eligibility(
                conn,
                self.config,
                self.org,
                self.branch_id,
                cust_id,
                "award_available",
                "whatsapp",
            )
        self.assertFalse(wa_elig.eligible)
        self.assertEqual(wa_elig.reason, "provider_suppressed")
        det_after = self._notice_read("detail", notice_id=notice_id)
        by_ch = {d["channel"]: d for d in det_after["dispatches"]}
        self.assertEqual(by_ch["whatsapp"]["state"], "permanent_rejected")
        self.assertEqual(by_ch["sms"]["state"], "queued")

    def test_portal_whatsapp_authentication_otp_delivery_and_channel_awareness(
        self,
    ) -> None:
        self.prepare()
        sender = reward_whatsapp.whatsapp_verification_sender_from_settings(self.config)
        assert isinstance(sender, WhatsAppVerificationSender)
        self.assertTrue(sender.supports_channel("whatsapp"))
        self.assertFalse(sender.supports_channel("sms"))
        self.assertFalse(sender.supports_channel("email"))

        client, _ = self._new_portal_member(
            "77" * 8, "Sofia", use_live_portal_sender=True
        )
        # Requesting WhatsApp OTP while whatsapp_available=False is refused with zero calls.
        self._pcall(
            client,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="Sofia",
            phone=SENTINEL_PHONE,
            whatsapp_available=False,
            timezone="America/Montevideo",
        )
        self._pcall(
            client,
            "contact_verify_request",
            status=409,
            password=PASSWORD,
            destination_type="phone",
            channel="whatsapp",
        )
        self.assertEqual(len(self.wa_server.requests), 0)

        # Enable whatsapp_available=True -> portal dispatches Meta Authentication OTP template.
        self._pcall(
            client,
            "private_update",
            password=PASSWORD,
            version=1,
            greeting_name="Sofia",
            phone=SENTINEL_PHONE,
            whatsapp_available=True,
            timezone="America/Montevideo",
        )
        req = self._pcall(
            client,
            "contact_verify_request",
            password=PASSWORD,
            destination_type="phone",
            channel="whatsapp",
        )
        self.assertEqual(len(self.wa_server.requests), 1)
        sent_body = self.wa_server.requests[0].json_body
        assert sent_body is not None
        self.assertEqual(sent_body["to"], SENTINEL_PHONE_DIGITS)
        self.assertEqual(sent_body["template"]["name"], "contact_verify_otp_es")
        otp_code = sent_body["template"]["components"][0]["parameters"][0]["text"]
        self.assertRegex(otp_code, r"^[0-9]{6}$")
        self.assertEqual(
            sent_body["template"]["components"][1]["parameters"][0]["text"], otp_code
        )

        # Confirming OTP verifies phone ownership.
        confirm = self._pcall(
            client,
            "contact_verify_confirm",
            challenge_id=req["challenge_id"],
            code=otp_code,
        )
        self.assertTrue(confirm["verified"])

    def test_offline_pos_portal_and_redemption_unaffected_when_cloud_api_down(
        self,
    ) -> None:
        client, _, notice_id, _ = self._seed_available_whatsapp_notice()
        # Simulate complete Meta Cloud API / internet outage.
        self.wa_server.stop()

        # 1. WhatsApp dispatch records clean transient_failed without crashing.
        det = self._notice_read("detail", notice_id=notice_id)
        res = self._notice_write(
            "dispatch_now", notice_id=notice_id, version=det["version"]
        )
        self.assertEqual(res["state"], "transient_failed")

        # 2. POS sale continues uninterrupted offline.
        sale = self._buy(client, 50000)
        self.assertIn("id", sale)

        # 3. Winner still sees award in local portal inbox and redeems it at counter offline.
        inbox = self._pcall(client, "reward_notices_list")
        self.assertEqual(len(inbox["items"]), 1)

        view = self._pcall(client, "view")
        award = view["campaigns"][0]["awards"][0]
        self.assertEqual(award["state"], "available")
        proof = str(award["proof"])
        self.assertTrue(proof)
        assert self._campaign_id is not None and self._closed_ts is not None
        delivered = command(
            self,
            "deliver",
            id=self._campaign_id,
            version=4,
            award=award["id"],
            proof=proof,
        )
        self.assertTrue(delivered["receipt"])

        # After redemption, pending transient_failed WhatsApp dispatch is auto-cancelled.
        with self.db.transaction() as conn:
            disp_after = conn.execute(
                "SELECT state, last_reason FROM reward_notice_dispatch WHERE notice_id=?",
                (notice_id,),
            ).fetchone()
            self.assertEqual(str(disp_after["state"]), "cancelled")
            self.assertEqual(str(disp_after["last_reason"]), "award_redeemed")

    def test_callback_server_handshake_and_grouped_events(self) -> None:
        self._seed_available_whatsapp_notice()
        settings = self.config.model_copy(
            update={"callback_origin": "https://hooks.example.test"}
        )
        client = self.enterContext(TestClient(callbacks.create_app(settings)))
        query = {
            "hub.mode": "subscribe",
            "hub.verify_token": callbacks.verify_token(settings),
            "hub.challenge": "1158201444",
        }
        reply = client.get(callbacks.WHATSAPP, params=query)
        self.assertEqual((reply.status_code, reply.text), (200, "1158201444"))
        for wrong in (
            {"hub.verify_token": "ñ"},
            {"hub.mode": "other"},
            {"hub.challenge": "<b>"},
        ):
            reply = client.get(callbacks.WHATSAPP, params={**query, **wrong})
            self.assertEqual(reply.status_code, 403)

        def suppressed() -> int:
            with self.db.transaction() as conn:
                return int(
                    conn.execute(
                        "SELECT count(*) FROM customer_contact_suppression"
                        " WHERE channel='whatsapp'"
                    ).fetchone()[0]
                )

        # An unknown result travels with a STOP that waited out a long outage
        late = str(int(time.time()) - 7200)
        body = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": WABA_ID,
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "messaging_product": "whatsapp",
                                    "metadata": {"phone_number_id": PHONE_NUMBER_ID},
                                    "statuses": [
                                        {
                                            "id": "wamid.UNKNOWN0001==",
                                            "status": "delivered",
                                            "timestamp": str(int(time.time())),
                                        }
                                    ],
                                    "messages": [
                                        {
                                            "from": SENTINEL_PHONE_DIGITS,
                                            "id": "wamid.INBOUND0001==",
                                            "timestamp": late,
                                            "type": "text",
                                            "text": {"body": "STOP"},
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
            }
        ).encode()
        before = suppressed()
        for secret, status, added in (
            ("forged-secret-0000", 403, 0),
            (SENTINEL_APP_SECRET, 204, 1),
        ):
            reply = client.post(
                callbacks.WHATSAPP,
                content=body,
                headers={"X-Hub-Signature-256": _sign_meta_webhook(body, secret)},
            )
            self.assertEqual(reply.status_code, status, reply.text)
            self.assertEqual(suppressed(), before + added)


if __name__ == "__main__":
    unittest.main()
