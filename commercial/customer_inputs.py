"""Strict inputs for the voluntary customer registry."""

import unicodedata
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator

from .models import Identifier, Input, Name, Version

Code = Annotated[str, StringConstraints(pattern="^[A-Fa-f0-9]{32}$", to_upper=True)]


class Scope(Input):
    """Select a branch in the current organization."""

    branch_id: Identifier


class Counter(Scope):
    """Record the point of service when operating a register."""

    register_id: Identifier | None = None


class Lookup(Counter):
    """Present a credential for a minimal preview."""

    action: Literal["lookup"]
    code: Code


class Visit(Counter):
    """Confirm the preview after in-person verification."""

    action: Literal["visit"]
    code: Code
    version: Version
    confirmed: bool

    @field_validator("confirmed")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        """Reject unconfirmed visits."""
        if not value:
            raise ValueError("Confirmation required")
        return value


class Profile(Input):
    """Collect a display alias and a language preference only."""

    name: Name
    language: Literal["en", "es-UY"]

    @field_validator("name")
    @classmethod
    def visible(cls, value: str) -> str:
        """Prevent invisible controls and directional overrides."""
        if not value.isprintable():
            raise ValueError("Printable alias required")
        return unicodedata.normalize("NFC", value)


class Enroll(Profile, Counter):
    """Capture separate decisions for registration and visit history."""

    action: Literal["enroll"]
    consent: bool
    visits: bool

    @field_validator("consent")
    @classmethod
    def voluntary(cls, value: bool) -> bool:
        """Require affirmative enrollment."""
        if not value:
            raise ValueError("Consent required")
        return value


class Search(Scope):
    """Seek a page by normalized alias and record ID."""

    action: Literal["search"]
    prefix: str = Field(default="", max_length=96)
    cursor: Identifier | None = None


class Subject(Scope):
    """Address a specific enrollment."""

    id: Identifier


class History(Subject):
    """Page through one subject's records."""

    action: Literal["history", "export"]
    before: Version | None = None


class Change(Subject):
    """Reject stale administrative commands."""

    version: Version


class Edit(Profile, Change):
    """Correct personal data without retaining old values."""

    action: Literal["edit"]


class Consent(Change):
    """Change the visit decision independently."""

    action: Literal["consent"]
    visits: bool


class Lifecycle(Change):
    """Change credential or registration status."""

    action: Literal["issue", "revoke", "close", "erase"]


Read = Annotated[Lookup | Search | History, Field(discriminator="action")]
Write = Annotated[
    Enroll | Visit | Edit | Consent | Lifecycle, Field(discriminator="action")
]
