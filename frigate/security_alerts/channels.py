"""Bounded media retrieval, structured verification and outbound transports."""

import base64
import hashlib
import hmac
import html
import http.client
import json
import re
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from pydantic import ConfigDict, Field, ValidationError

from frigate.util.env import substitute_frigate_vars

from .config import (
    Endpoint,
    SecurityAlertsConfig,
    Settings,
    Severity,
    Voice,
    private_operator,
)
from .store import Record


class Verdict(Settings):
    model_config = ConfigDict(strict=True)
    threat_detected: bool
    category: Literal[
        "intrusion",
        "perimeter_climbing",
        "glass_break",
        "disturbance",
        "benign",
        "unknown",
    ]
    confidence: float = Field(ge=0, le=1)
    summary: str = Field(min_length=1, max_length=240)
    recommended_severity: Severity


def clip_ready(item: Record) -> bool:
    """Check ownership and recording availability before exposing a link."""
    from frigate.models import Event

    if not re.fullmatch(r"[0-9]+\.[0-9]+-[a-zA-Z0-9]+", item["event"]):
        return False
    event = Event.get_or_none(Event.id == item["event"], Event.camera == item["camera"])
    return bool(event and event.has_clip and event.end_time is not None)


def fetch_image(path: str, timeout: int) -> bytes:
    """Read one JPEG from the internal Frigate origin."""
    with requests.Session() as session:
        session.trust_env = False
        with session.get(
            f"http://127.0.0.1:5000/api/{path}",
            timeout=timeout,
            allow_redirects=False,
            stream=True,
        ) as response:
            if response.status_code == 200 and response.headers.get(
                "Content-Type", ""
            ).startswith("image/jpeg"):
                data = response.raw.read(5_000_001)
                if (
                    len(data) <= 5_000_000
                    and data.startswith(b"\xff\xd8\xff")
                    and data.endswith(b"\xff\xd9")
                ):
                    return data
    return b""


def snapshot(item: Record, timeout: int) -> bytes:
    """Use only the internal Frigate origin and known camera or event IDs."""
    from frigate.models import Event

    camera = item["camera"]
    event = item["event"]
    if not re.fullmatch(r"[\w-]{1,64}", camera, re.ASCII) or camera == "system":
        return b""
    path = f"{camera}/latest.jpg"
    if event:
        if not re.fullmatch(
            r"[0-9]+\.[0-9]+-[a-zA-Z0-9]+", event
        ) or not Event.get_or_none(Event.id == event, Event.camera == camera):
            return b""
        path = f"events/{event}/snapshot.jpg"
    return fetch_image(path, timeout)


def post(
    url: str,
    payload: Record,
    timeout: int,
    headers: dict[str, str] | None = None,
    sign: tuple[str, str] | None = None,
    files: dict[str, Any] | None = None,
    form: bool = False,
) -> tuple[bytes, str]:
    """Avoid redirects, ambient proxies and logging token-bearing URLs."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("HTTPS endpoint required")
    req = requests.Request(
        "POST",
        url,
        headers=headers,
        json=None if files or form else payload,
        data=payload if files or form else None,
        files=files,
    ).prepare()
    if sign:
        if not isinstance(req.body, bytes):
            raise ValueError("Expected a binary request body")
        name, secret = sign
        req.headers[name] = hmac.new(
            secret.encode(), req.body, hashlib.sha256
        ).hexdigest()
    conn = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=timeout)
    try:
        conn.request("POST", parts.path, req.body, dict(req.headers))
        response = conn.getresponse()
        body = response.read(1_000_001)
        if not 200 <= response.status < 300 or len(body) > 1_000_000:
            raise OSError("Invalid upstream response")
        return body, response.getheader("X-Security-Signature", "")
    finally:
        conn.close()


class VlmVerifier:
    def __init__(self, config: SecurityAlertsConfig) -> None:
        self.config = config

    def verify(self, item: Record, image: bytes) -> Record:
        """Preserve every alarm even if the verifier fails or disagrees."""
        target = self.config.vlm
        if not target or not item["verify"]:
            return {"vlm_status": "disabled"}
        if not image:
            if self.config.dry_run:
                simulated = Verdict(
                    threat_detected=False,
                    category="unknown",
                    confidence=0.0,
                    summary="Simulation",
                    recommended_severity=item["severity"],
                )
                return {"vlm_status": "simulated", "verdict": simulated.model_dump()}
            return {"vlm_status": "unavailable"}
        context = {k: item[k] for k in ("camera", "zone", "category", "event")}
        context["time"] = local_time(item, self.config)
        content = [
            {"type": "text", "text": json.dumps(context)},
            {
                "type": "image_url",
                "image_url": {
                    "url": "data:image/jpeg;base64," + base64.b64encode(image).decode()
                },
            },
        ]
        payload = {
            "model": target.model,
            "messages": [{"role": "user", "content": content}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "verdict",
                    "strict": True,
                    "schema": Verdict.model_json_schema(),
                },
            },
        }
        try:
            raw, _ = post(
                str(target.url),
                payload,
                self.config.timeout_seconds,
                {"Authorization": "Bearer " + substitute_frigate_vars(target.secret)},
            )
            result = Verdict.model_validate_json(
                json.loads(raw)["choices"][0]["message"]["content"]
            )
            return {"vlm_status": "verified", "verdict": result.model_dump()}
        except (ValidationError, ValueError, KeyError, TypeError, IndexError):
            return {"vlm_status": "invalid_response"}
        except (OSError, http.client.HTTPException):
            return {"vlm_status": "unavailable"}


def local_time(item: Record, config: SecurityAlertsConfig) -> str:
    """Format incident time with the configured offset."""
    return datetime.fromtimestamp(item["created"], ZoneInfo(config.timezone)).isoformat(
        timespec="seconds"
    )


def message(item: Record, config: SecurityAlertsConfig) -> str:
    """Render the same evidence for live and simulated deliveries."""
    es = config.language == "es"
    status = item["vlm_status"]
    summary = item.get("verdict", {}).get("summary", "")
    if status != "verified":
        summary = "no verificado por IA" if es else "not verified by AI"
    title = "Alerta de seguridad" if es else "Security alert"
    body = f"{title} [{item['severity']}] {item['category']}\n{item['camera']} / {item['zone']} · {local_time(item, config)}\n{status}: {summary}"
    if config.public_url and re.fullmatch(
        r"[0-9]+\.[0-9]+-[a-zA-Z0-9]+", item["event"]
    ):
        body += f"\n{str(config.public_url).rstrip('/')}/api/events/{item['event']}/clip.mp4"
    return body


class AlertChannel(Protocol):
    def send(self, job: Record, item: Record, image: bytes) -> str | None:
        """Deliver one idempotently identified notification."""
        ...


class DryRunProvider:
    def __init__(self, config: SecurityAlertsConfig) -> None:
        self.config = config

    def send(self, job: Record, item: Record, image: bytes) -> str | None:
        """Exercise rendering without any network traffic."""
        message(item, self.config)
        return None


class EmailSmtpChannel(DryRunProvider):
    def send(self, job: Record, item: Record, image: bytes) -> None:
        """Send escaped alternatives over authenticated TLS."""
        cfg = self.config.email
        if not cfg:
            raise ValueError("SMTP disabled")
        name = job["id"].split(":")[-1]
        recipient = next(
            (p.email for p in self.config.responders if p.name == name and p.email),
            None if name else cfg.recipient,
        )
        if not recipient:
            raise ValueError("Unknown recipient")
        self.deliver(
            recipient,
            f"Frigate [{item['severity']}] {item['category']}",
            message(item, self.config),
            image,
        )

    def deliver(self, to: str, subject: str, body: str, image: bytes = b"") -> None:
        """Send one text to one address."""
        cfg = self.config.email
        if not cfg:
            raise ValueError("SMTP disabled")
        mail = EmailMessage()
        mail["From"], mail["To"] = cfg.sender, to
        mail["Subject"] = subject
        mail.set_content(body)
        mail.add_alternative(f"<pre>{html.escape(body)}</pre>", subtype="html")
        if image:
            mail.add_attachment(
                image, maintype="image", subtype="jpeg", filename="snapshot.jpg"
            )
        ctx = ssl.create_default_context()
        timeout = self.config.timeout_seconds
        with (
            smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=timeout, context=ctx)
            if cfg.implicit_tls
            else smtplib.SMTP(cfg.host, cfg.port, timeout=timeout)
        ) as server:
            if not cfg.implicit_tls:
                server.starttls(context=ctx)
            server.login(cfg.sender, substitute_frigate_vars(cfg.password))
            server.send_message(mail)


class TelegramChannel(DryRunProvider):
    def call(self, method: str, data: Record, image: bytes = b"") -> Any:
        """Use only Telegram's Bot API and the configured bot."""
        cfg = self.config.telegram
        if not cfg:
            raise ValueError("Telegram disabled")
        token = substitute_frigate_vars(cfg.token)
        files = {"photo": ("snapshot.jpg", image, "image/jpeg")} if image else None
        body, _ = post(
            f"https://api.telegram.org/bot{token}/{method}",
            data,
            self.config.timeout_seconds,
            files=files,
        )
        response = json.loads(body)
        if response.get("ok") is not True:
            raise OSError("Telegram rejected request")
        return response["result"]

    def send(self, job: Record, item: Record, image: bytes) -> None:
        """Bind action buttons to a single incident and recipient."""
        es = self.config.language == "es"
        actions = {
            "ack": "Reconocer" if es else "ACK",
            "false_alarm": "Falsa alarma" if es else "False alarm",
            "confirm_threat": "Confirmar intrusión" if es else "Confirm intrusion",
            "silence": "Silenciar 15 min" if es else "Mute 15 min",
        }
        if self.config.relay:
            actions["deterrence"] = "Activar disuasión" if es else "Activate deterrence"
        markup = {
            "inline_keyboard": [
                [{"text": label, "callback_data": f"{item['id']}:{action}"}]
                for action, label in actions.items()
            ]
        }
        chat = int(job["id"].split(":")[-1])
        if (
            not self.config.telegram
            or chat not in self.config.telegram.allowed_chat_ids
        ):
            raise ValueError("Unknown recipient")
        data = {
            "chat_id": chat,
            "reply_markup": json.dumps(markup) if image else markup,
            "caption" if image else "text": message(item, self.config)[:1024],
        }
        if job["channel"] == "clip":
            if not clip_ready(item):
                raise OSError("Clip not ready")
            message_id = job["id"].split(":")[2]
            markup["inline_keyboard"].append(
                [
                    {
                        "text": "Ver video" if es else "View clip",
                        "url": message(item, self.config).splitlines()[-1],
                    }
                ]
            )
            self.call(
                "editMessageReplyMarkup",
                {
                    "chat_id": chat,
                    "message_id": int(message_id),
                    "reply_markup": markup,
                },
            )
            return
        if self.config.public_url and item["event"]:
            data["caption" if image else "text"] = message(
                {**item, "event": ""}, self.config
            )[:1024]
        result = self.call("sendPhoto" if image else "sendMessage", data, image)
        if self.config.public_url and item["event"]:
            job["clip_index"] = f"{result['message_id']}:media:{chat}"

    def authorize(self, query: Record) -> tuple[str, str, str]:
        """Require both an allowed chat and a named, allowed human."""
        cfg = self.config.telegram
        user = query["from"]
        if (
            not cfg
            or user["is_bot"]
            or user["id"] not in cfg.allowed_user_ids
            or query["message"]["chat"]["id"] not in cfg.allowed_chat_ids
        ):
            raise PermissionError("Unauthorized callback")
        i, action = query["data"].split(":")
        if not re.fullmatch("[a-f0-9]{32}", i) or action not in (
            "ack",
            "confirm_threat",
            "false_alarm",
            "silence",
            "deterrence",
        ):
            raise ValueError("Invalid callback")
        return i, action, f"telegram/{user['id']}"


def contact(job: Record, config: SecurityAlertsConfig) -> str:
    """Resolve the account or number of a job, which carries only a name."""
    channel = job["channel"]
    name = job["id"].split(":")[-1]
    account = getattr(config, channel)
    if name.startswith("#") and account:
        if channel == "push":
            return name[1:] if name[1:] in account.users else ""
        index = int(name[1:])
        return account.recipients[index] if index < len(account.recipients) else ""
    for person in config.responders:
        if person.name == name:
            value = person.user if channel == "push" else getattr(person, channel)
            return value or ""
    return ""


def brief(item: Record, config: SecurityAlertsConfig) -> str:
    """Say what happened, where and when, without the model's opinion."""
    es = config.language == "es"
    names = {
        "intrusion": ("Intrusión", "Intrusion"),
        "glass_shatter": ("Rotura de vidrio", "Broken glass"),
        "audio_critical": ("Sonido crítico", "Critical sound"),
        "camera_offline": ("Cámara sin conexión", "Camera offline"),
        "camera_obscured": ("Cámara tapada, revisala", "Camera covered, check it"),
        "camera_blurred": ("Cámara borrosa, revisala", "Camera blurred, check it"),
        "camera_moved": (
            "La cámara muestra otra vista, revisala",
            "Camera shows another view, check it",
        ),
        "test": ("Prueba", "Test"),
    }
    names_for = names.get(item["category"])
    title = names_for[0 if es else 1] if names_for else item["category"]
    place = item["camera"] + (f" / {item['zone']}" if item["zone"] else "")
    return f"{title} · {place} · {local_time(item, config)[11:16]}"


def link(item: Record, config: SecurityAlertsConfig) -> str:
    """Point at the incident inside the app."""
    base = str(config.public_url).rstrip("/") if config.public_url else ""
    return f"{base}/incidents?id={item['id']}"


class PushClient(Protocol):
    def deliver(
        self, user: str, camera: str, title: str, message: str, url: str, event: str
    ) -> bool:
        """Send to every device of one account and report whether one accepted."""
        ...


class PushChannel(DryRunProvider):
    client: PushClient | None = None

    def send(self, job: Record, item: Record, image: bytes) -> None:
        """Reuse the devices registered in the app's notification settings."""
        user = contact(job, self.config)
        es = self.config.language == "es"
        if not self.client or not user:
            raise ValueError("Push unavailable")
        if not self.client.deliver(
            user,
            item["camera"],
            "Alerta de seguridad" if es else "Security alert",
            brief(item, self.config),
            f"/incidents?id={item['id']}",
            item["event"],
        ):
            raise OSError("No device accepted the notification")


class SmsChannel(DryRunProvider):
    def send(self, job: Record, item: Record, image: bytes) -> None:
        """Send one short text through Twilio."""
        cfg = self.config.sms
        number = contact(job, self.config)
        if not cfg or not number:
            raise ValueError("SMS unavailable")
        text = brief(item, self.config)
        if self.config.public_url:
            text += " " + link(item, self.config)
        data = {"To": number, "Body": text}
        if cfg.sender:
            data["From"] = cfg.sender
        elif cfg.messaging_service_sid:
            data["MessagingServiceSid"] = cfg.messaging_service_sid
        login = f"{cfg.account_sid}:{substitute_frigate_vars(cfg.token)}"
        post(
            f"https://api.twilio.com/2010-04-01/Accounts/{cfg.account_sid}/Messages.json",
            data,
            self.config.timeout_seconds,
            {"Authorization": "Basic " + base64.b64encode(login.encode()).decode()},
            form=True,
        )


class WhatsAppChannel(DryRunProvider):
    def send(self, job: Record, item: Record, image: bytes) -> None:
        """Send the approved template with the description as its only variable."""
        cfg = self.config.whatsapp
        number = contact(job, self.config)
        if not cfg or not number:
            raise ValueError("WhatsApp unavailable")
        post(
            f"https://graph.facebook.com/v23.0/{cfg.phone_number_id}/messages",
            {
                "messaging_product": "whatsapp",
                "to": number.removeprefix("+"),
                "type": "template",
                "template": {
                    "name": cfg.template,
                    "language": {"code": cfg.template_language},
                    "components": [
                        {
                            "type": "body",
                            "parameters": [
                                {"type": "text", "text": brief(item, self.config)}
                            ],
                        }
                    ],
                },
            },
            self.config.timeout_seconds,
            {"Authorization": "Bearer " + substitute_frigate_vars(cfg.token)},
        )


class SignedGateway:
    def __init__(self, config: SecurityAlertsConfig) -> None:
        self.config = config

    def signed(
        self,
        target: Endpoint,
        job: Record,
        data: Record,
        header: str = "X-Security-Signature",
    ) -> tuple[bytes, str]:
        """Authenticate exact JSON bytes and identify repeated deliveries."""
        return post(
            str(target.url),
            {"version": 1, "job": job["id"], **data},
            target.response_timeout_seconds
            if isinstance(target, Voice)
            else self.config.timeout_seconds,
            {"Idempotency-Key": job["id"]},
            (header, substitute_frigate_vars(target.secret)),
        )


class WebhookChannel(SignedGateway):
    def send(self, job: Record, item: Record, image: bytes) -> None:
        """Publish an incident without credentials or local paths."""
        if not self.config.webhook:
            raise ValueError("Webhook disabled")
        self.signed(
            self.config.webhook, job, {"incident": item}, self.config.webhook.header
        )


class VoiceEscalationProvider(Protocol):
    def send(self, job: Record, item: Record, image: bytes) -> str | None:
        """Request an operator response."""
        ...


class SipAsteriskProvider(SignedGateway):
    def send(self, job: Record, item: Record, image: bytes) -> str | None:
        """Accept signed DTMF only for the pending private operator call."""
        cfg = self.config.voice
        if not cfg:
            raise ValueError("Voice disabled")
        operator = cfg.contacts[int(job["id"].split(":")[-1])]
        if not private_operator(operator):
            raise ValueError("Private operator required")
        raw, sig = self.signed(
            cfg,
            job,
            {
                "operator": operator,
                "incident": item["id"],
                "category": item["category"],
            },
        )
        expected = hmac.new(
            substitute_frigate_vars(cfg.secret).encode(), raw, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, sig):
            raise PermissionError("Invalid gateway signature")
        result = json.loads(raw)
        if result["job"] != job["id"] or result["operator"] != operator:
            raise PermissionError("Wrong call")
        return {"1": "ack", "2": "false_alarm", "9": "confirm_threat"}.get(
            result["digit"]
        )


class DeterrenceActuator(SignedGateway):
    def send(self, job: Record, item: Record, image: bytes) -> None:
        """Require a hardware-side lease in addition to scheduled shutdown."""
        cfg = self.config.relay
        if not cfg:
            raise ValueError("Relay disabled")
        on = job["channel"] == "on"
        self.signed(
            cfg,
            job,
            {
                "active": on,
                "max_duration_seconds": cfg.max_duration_seconds if on else 0,
            },
        )
