"""Deployment limits for a single authorized installation."""

from pydantic import BaseModel, ConfigDict, Field


class Limits(BaseModel):
    """Keep intake, retention and reporting bounded."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    queue: int = Field(default=1024, ge=1, le=1024)
    tracks: int = Field(default=2048, ge=1, le=2048)
    ordering: float = Field(default=2, ge=0, le=10)
    expiry: int = Field(default=120, ge=15, le=600)
    batch: int = Field(default=100, ge=1, le=100)
    wait_ms: int = Field(default=250, ge=10, le=250)
    retention_days: int = Field(default=90, ge=1, le=3650)
    business_hour: int = Field(default=0, ge=0, le=23)
    export_rows: int = Field(default=10000, ge=1, le=10000)
    allow_export: bool = False
