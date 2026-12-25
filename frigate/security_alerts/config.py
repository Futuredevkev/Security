"""Validated security policy and delivery configuration."""

import hashlib
import re
from datetime import date
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from frigate.util.env import substitute_frigate_vars

Mode = Literal["armed_home", "armed_away", "disarmed"]
Severity = Literal["low", "medium", "high", "critical"]
Name = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
Secret = Annotated[str, Field(pattern=r"^\{FRIGATE_[A-Z0-9_]+\}$")]
Phone = Annotated[str, Field(pattern=r"^\+[1-9][0-9]{7,14}$")]
Hour = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
Seconds = Annotated[int, Field(ge=1, le=86400, strict=True)]
# Channels that tell a person about an incident
MESSAGES = ("push", "telegram", "whatsapp", "sms", "email", "webhook")
Kind = Literal["intrusion", "glass_shatter", "audio_critical", "sabotage"]


class Settings(BaseModel):
    model_config = ConfigDict(
        extra="forbid", hide_input_in_errors=True, allow_inf_nan=False
    )


class Schedule(Settings):
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1)
    start: Hour
    end: Hour
    mode: Mode


class Rule(Settings):
    camera: Name
    zone: Name | None = None
    kind: Kind = "intrusion"
    modes: list[Mode] = Field(default=["armed_home", "armed_away"], min_length=1)
    severity: Severity = "high"
    min_duration_seconds: int = Field(default=0, ge=0, le=3600)
    correlation_seconds: int = Field(default=0, ge=0, le=300)
    verify: bool = True

    @property
    def revision(self) -> str:
        """Identify these exact values, so answers about older ones stay apart."""
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()[:16]

    @model_validator(mode="after")
    def validate_rule(self) -> Self:
        """Reject ambiguous audio or video rules."""
        if (
            self.kind == "sabotage"
            or (self.kind != "intrusion" and (self.zone or self.min_duration_seconds))
            or (self.kind == "intrusion" and self.correlation_seconds)
        ):
            raise ValueError(
                "Use camera-wide audio correlation or zone-based intrusion"
            )
        return self


class Telegram(Settings):
    token: Secret
    allowed_chat_ids: list[int] = Field(min_length=1)
    allowed_user_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1)


class Email(Settings):
    host: str = Field(pattern=r"^[a-zA-Z0-9.-]+$")
    port: int = Field(default=587, ge=1, le=65535)
    implicit_tls: bool = False
    sender: str = Field(pattern=r"^[^\s<>@,]+@[^\s<>@,]+$")
    recipient: str = Field(pattern=r"^[^\s<>@,]+@[^\s<>@,]+$")
    password: Secret


class Push(Settings):
    """Accounts that receive incidents on their registered devices."""

    users: list[Annotated[str, Field(pattern=r"^[^:\s]{1,30}$")]] = Field(
        min_length=1, max_length=20
    )


class Sms(Settings):
    account_sid: str = Field(pattern=r"^AC[0-9a-f]{32}$")
    token: Secret
    sender: Phone | None = None
    messaging_service_sid: str | None = Field(default=None, pattern=r"^MG[0-9a-f]{32}$")
    recipients: list[Phone] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def validate_sender(self) -> Self:
        """Send from one number or one messaging service."""
        if (self.sender is None) == (self.messaging_service_sid is None):
            raise ValueError("Use a sender or a messaging service")
        return self


class WhatsApp(Settings):
    phone_number_id: str = Field(pattern=r"^[0-9]{5,32}$")
    token: Secret
    template: str = Field(pattern=r"^[a-z0-9_]{1,512}$")
    template_language: str = Field(default="es", pattern=r"^[a-z]{2}(_[A-Z]{2})?$")
    recipients: list[Phone] = Field(min_length=1, max_length=10)


class Endpoint(Settings):
    url: HttpUrl
    secret: Secret


class Webhook(Endpoint):
    header: str = Field(
        default="X-Security-Signature", pattern=r"^X-[A-Za-z0-9-]{1,48}$"
    )


class Vision(Endpoint):
    model: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")


def private_operator(value: str) -> bool:
    """Only accept named private SIP accounts without dialing syntax."""
    return bool(re.fullmatch(r"operator_[a-z]{2,32}", value))


class Voice(Endpoint):
    contacts: list[str] = Field(min_length=1, max_length=8)
    fallback_seconds: Seconds = 45
    response_timeout_seconds: int = Field(default=30, ge=1, le=90)
    immediate_critical: bool = False

    @model_validator(mode="after")
    def validate_contacts(self) -> Self:
        """Keep emergency numbers and external destinations out of the gateway."""
        if not all(map(private_operator, self.contacts)) or len(
            set(self.contacts)
        ) != len(self.contacts):
            raise ValueError("Use distinct private operator aliases")
        return self


class Responder(Settings):
    """A person who attends incidents without administering the recorder."""

    name: Name
    user: str | None = Field(default=None, min_length=1, max_length=30)
    email: str | None = Field(default=None, pattern=r"^[^\s<>@,]+@[^\s<>@,]+$")
    telegram_chat_id: int | None = None
    voice_contact: str | None = None
    push: bool = False
    sms: Phone | None = None
    whatsapp: Phone | None = None

    @model_validator(mode="after")
    def validate_responder(self) -> Self:
        """Require at least one way to reach or identify the person."""
        contacts = (
            self.user,
            self.email,
            self.telegram_chat_id,
            self.voice_contact,
            self.sms,
            self.whatsapp,
        )
        if not any(contacts):
            raise ValueError("Give each responder an account or a contact")
        if self.push and not self.user:
            raise ValueError("Push needs the account of the responder")
        return self


class Shift(Settings):
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1)
    start: Hour
    end: Hour
    cameras: list[Name] = []
    primary: list[Name] = Field(min_length=1)
    backup: list[Name] = []


class Relay(Endpoint):
    max_duration_seconds: int = Field(default=15, ge=1, le=120)


class Heartbeat(Endpoint):
    site: Name
    interval_seconds: int = Field(default=60, ge=30, le=3600)


class Tamper(Settings):
    """Fixed cameras whose usual view is compared from time to time."""

    cameras: list[Name] = Field(min_length=1)
    night_vision: list[Name] = []
    interval_seconds: int = Field(default=30, ge=10, le=600)
    confirm_seconds: int = Field(default=120, ge=30, le=3600)
    severity: Severity = "high"

    @model_validator(mode="after")
    def validate_cameras(self) -> Self:
        """Night vision describes cameras of this list."""
        if not set(self.night_vision) <= set(self.cameras):
            raise ValueError("Add the night vision cameras to cameras")
        return self


class Summary(Settings):
    """A daily message about incidents and equipment, for the owner."""

    time: Hour = "08:00"
    telegram: int | None = None
    email: bool = False


class SecurityAlertsConfig(Settings):
    enabled: bool = Field(default=False, strict=True)
    dry_run: bool = Field(default=True, strict=True)
    language: Literal["es", "en"] = "es"
    timezone: str = "UTC"
    base_mode: Mode = "disarmed"
    schedules: list[Schedule] = []
    holidays: dict[date, Mode] = {}
    rules: list[Rule] = []
    authorized_faces: list[str] = []
    confidence: float = Field(default=0.95, ge=0, le=1)
    never_suppress: list[Kind] = ["glass_shatter", "audio_critical", "sabotage"]
    cooldown_seconds: Seconds = 90
    ack_timeout_seconds: Seconds = 60
    offline_threshold_seconds: Seconds = 30
    disk_min_mb: int = Field(default=1024, ge=0)
    per_minute: int = Field(default=30, ge=1, le=600)
    retention_days: int | None = Field(default=None, ge=7, le=3650)
    preserve_video: bool = True
    evidence_max_mb: int = Field(default=5120, ge=100)
    timeout_seconds: int = Field(default=5, ge=1, le=15)
    public_url: HttpUrl | None = None
    wan_url: HttpUrl | None = None
    telegram: Telegram | None = None
    email: Email | None = None
    webhook: Webhook | None = None
    push: Push | None = None
    sms: Sms | None = None
    whatsapp: WhatsApp | None = None
    voice: Voice | None = None
    relay: Relay | None = None
    vlm: Vision | None = None
    heartbeat: Heartbeat | None = None
    tamper: Tamper | None = None
    summary: Summary | None = None
    responders: list[Responder] = []
    shifts: list[Shift] = []
    backup_after_seconds: Seconds = 60

    def validate_responders(self) -> None:
        """Reject shifts and contacts that would silently reach nobody."""
        names = [person.name for person in self.responders]
        users = [person.user for person in self.responders if person.user]
        if len(set(names)) != len(names) or len(set(users)) != len(users):
            raise ValueError("Use distinct responder names and accounts")
        for shift in self.shifts:
            if not set(shift.primary + shift.backup) <= set(names):
                raise ValueError("Unknown responder in a shift")
        chats = self.telegram.allowed_chat_ids if self.telegram else []
        if self.summary:
            if self.summary.telegram and self.summary.telegram not in chats:
                raise ValueError("Add the summary chat to allowed_chat_ids")
            if self.summary.email and not self.email:
                raise ValueError("The summary by email needs the email channel")
        contacts = self.voice.contacts if self.voice else []
        for person in self.responders:
            if person.telegram_chat_id and person.telegram_chat_id not in chats:
                raise ValueError("Add the responder chat to allowed_chat_ids")
            if person.voice_contact and person.voice_contact not in contacts:
                raise ValueError("Add the responder to the voice contacts")
            for channel in ("email", "push", "sms", "whatsapp"):
                if getattr(person, channel) and not getattr(self, channel):
                    raise ValueError(f"Responder {channel} needs the {channel} channel")

    @model_validator(mode="after")
    def validate_settings(self) -> Self:
        """Resolve references during config loading while retaining only placeholders."""
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Invalid time zone") from exc
        self.validate_responders()
        urls = [self.public_url, self.wan_url]
        refs = []
        for target in (
            self.webhook,
            self.voice,
            self.relay,
            self.vlm,
            self.heartbeat,
        ):
            if target:
                urls.append(target.url)
                refs.append(target.secret)
        if self.email:
            refs.append(self.email.password)
        for account in (self.telegram, self.sms, self.whatsapp):
            if account:
                refs.append(account.token)
        for url in urls:
            if url and (
                url.scheme != "https"
                or url.port == 5000
                or url.username
                or url.password
                or url.query
                or url.fragment
            ):
                raise ValueError("Use HTTPS without credentials, query or fragment")
        if self.enabled:
            if self.relay and self.voice and self.relay.url == self.voice.url:
                raise ValueError("Use distinct voice and actuator endpoints")
            for ref in refs:
                value = substitute_frigate_vars(ref)
                if not value or value == ref or any(c in value for c in "\r\n"):
                    raise ValueError(f"Missing or invalid {ref}")
            if (
                self.heartbeat
                and len(substitute_frigate_vars(self.heartbeat.secret)) < 32
            ):
                raise ValueError("Use a heartbeat secret of at least 32 characters")
            if self.telegram and not re.fullmatch(
                r"[0-9]+:[\w-]+", substitute_frigate_vars(self.telegram.token)
            ):
                raise ValueError("Invalid Telegram token reference")
            if not self.dry_run and not any(
                getattr(self, channel) for channel in MESSAGES
            ):
                raise ValueError("Live mode requires a notification channel")
        return self
