"""What each feature needs before people use it with real customers and staff.

Some conditions come from the configuration. Others are reviews that a person does
outside the application, and here the owner only records who did them and when.
"""

import sqlite3
from typing import Literal

from .models import ChannelMaturity, Settings
from .store import Row

Feature = Literal[
    "sales",
    "customers",
    "private_profiles",
    "portal",
    "campaigns",
    "team",
    "incentives",
    "reward_email",
    "reward_sms",
    "reward_whatsapp",
    "reward_push",
    "staff_chat",
    "imports",
    "assistance",
]
Review = Literal[
    "fiscal_review",
    "legal_review",
    "privacy_notice",
    "key_custody",
    "labor_review",
]

REVIEWS: dict[Feature, tuple[Review, ...]] = {
    "sales": ("fiscal_review",),
    "customers": ("legal_review", "privacy_notice"),
    "private_profiles": ("legal_review", "privacy_notice", "key_custody"),
    "portal": ("legal_review", "privacy_notice"),
    "campaigns": ("legal_review",),
    "team": ("labor_review",),
    "incentives": ("labor_review",),
    "reward_email": ("legal_review",),
    "reward_sms": ("legal_review",),
    "reward_whatsapp": ("legal_review",),
    "reward_push": ("legal_review",),
    "staff_chat": (),
    "imports": (),
    "assistance": (),
}


def _maturity(maturity: ChannelMaturity) -> dict[str, bool]:
    return {
        "provider_tested": maturity in ("provider_tested", "live_enabled"),
        "provider_live": maturity == "live_enabled",
    }


def _features(settings: Settings, policy: Row) -> dict[Feature, dict[str, bool] | None]:
    """Return the automatic checks of each feature, or None while it is off."""
    sales = settings.sales
    customers = settings.customers
    found: dict[Feature, dict[str, bool] | None] = {
        "sales": {} if sales else None,
        "customers": {} if customers else None,
        "private_profiles": {} if customers and settings.private_profiles else None,
        "portal": {} if settings.portal_origin else None,
        "campaigns": {} if sales and customers else None,
        "team": {} if sales and settings.team else None,
        "incentives": {} if sales and settings.team else None,
        "staff_chat": _maturity(settings.telegram.maturity)
        if sales and settings.telegram
        else None,
        # No reader for a real point of sale exists yet, only the local simulation
        "imports": {"pos_connector": False} if sales else None,
        "assistance": {"exercise_only": False}
        if customers and settings.synthetic_assistance
        else None,
    }
    email, sms, whatsapp = settings.smtp, settings.sms, settings.whatsapp
    push = settings.push if settings.push and settings.push.enabled else None
    channels: tuple[tuple[Feature, str, ChannelMaturity | None], ...] = (
        ("reward_email", "email", email.maturity if email else None),
        ("reward_sms", "sms", sms.maturity if sms else None),
        ("reward_whatsapp", "whatsapp", whatsapp.maturity if whatsapp else None),
        ("reward_push", "push", push.maturity if push else None),
    )
    for feature, name, maturity in channels:
        found[feature] = (
            {
                **_maturity(maturity),
                "sending": bool(
                    settings.reward_dispatcher
                    and policy.get("dispatcher_enabled")
                    and not policy.get("paused")
                    and policy.get(name + "_enabled")
                ),
                "real_recipients": policy.get("rehearsal") == 0,
            }
            if sales and customers and maturity
            else None
        )
    return found


def evaluate(conn: sqlite3.Connection, settings: Settings, org: str) -> list[Row]:
    """Describe every feature: off, in rehearsal or ready, and what it still needs."""
    policy = conn.execute(
        "SELECT * FROM reward_dispatch_policy WHERE organization_id=?", (org,)
    ).fetchone()
    reviews = {
        (row["feature"], row["condition"]): row
        for row in conn.execute(
            """SELECT r.feature,r.condition,r.note,r.ts,u.username
            FROM readiness_review r JOIN users u ON u.id=r.actor_id
            WHERE r.organization_id=?""",
            (org,),
        )
    }
    items = []
    for feature, checks in _features(settings, dict(policy) if policy else {}).items():
        conditions: list[Row] = [
            {"name": name, "met": met, "review": None}
            for name, met in (checks or {}).items()
        ]
        for name in REVIEWS[feature]:
            row = reviews.get((feature, name))
            conditions.append(
                {
                    "name": name,
                    "met": row is not None,
                    "review": {
                        "username": row["username"],
                        "ts": row["ts"],
                        "note": row["note"],
                    }
                    if row
                    else {},
                }
            )
        met = all(condition["met"] for condition in conditions)
        items.append(
            {
                "feature": feature,
                "state": "off" if checks is None else "ready" if met else "rehearsal",
                "conditions": conditions,
            }
        )
    return items


def in_rehearsal(conn: sqlite3.Connection, settings: Settings, org: str) -> list[str]:
    """Name the features that must keep using made-up data."""
    return [
        item["feature"]
        for item in evaluate(conn, settings, org)
        if item["state"] == "rehearsal"
    ]
