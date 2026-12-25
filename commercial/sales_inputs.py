"""Bounded staff operations. All amounts are integer minor units."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from .customer_inputs import Code, Counter
from .loyalty_rules import Program
from .models import Identifier, Input, Name, Version

Money = Annotated[int, Field(ge=0, le=10**11)]
Positive = Annotated[int, Field(gt=0, le=10**11)]
Signed = Annotated[int, Field(ge=-(10**11), le=10**11)]
Currency = Literal["UYU", "USD", "BRL", "ARS", "EUR"]


class Payments(Input):
    """Payment allocation. Store only the channel, never card details."""

    cash: Money = 0
    card: Money = 0
    transfer: Money = 0
    other: Money = 0

    def total(self) -> int:
        """Sum exact channel amounts."""
        return self.cash + self.card + self.transfer + self.other


class Item(Input):
    """Optional product reference and line total."""

    sku: str = Field(pattern="^[a-zA-Z0-9_.-]{1,48}$")
    quantity: int = Field(gt=0, le=100000)
    amount: Money


class Open(Counter):
    action: Literal["open"]
    opening: Money


class Close(Counter):
    action: Literal["close"]
    declared: Money
    reason: Name | None = None


class Cash(Counter):
    action: Literal["cash"]
    amount: Signed
    reason: Name


class Credit(Input):
    """Proposed credit in exact basis points."""

    mode: Literal["none", "pending", "individual", "shared", "collective"]
    shares: dict[Identifier, Annotated[int, Field(gt=0, le=10000)]] = Field(
        default_factory=dict, max_length=8
    )

    @model_validator(mode="after")
    def validate_split(self) -> "Credit":
        """Reject ambiguous splits and repeated credit."""
        n = len(self.shares)
        if (
            self.mode == "individual"
            and n != 1
            or self.mode == "shared"
            and n < 2
            or self.mode not in ("individual", "shared")
            and n
            or n
            and sum(self.shares.values()) != 10000
        ):
            raise ValueError("Invalid allocation")
        return self


class Conversion(Input):
    """Bind the review to the exact lease and price rules."""

    id: Identifier
    version: Version
    policy: str = Field(pattern="^[0-9a-f]{64}$")


class Purchase(Counter):
    action: Literal["purchase"]
    amount: Positive
    code: Code | None = None
    payments: Payments
    items: list[Item] = Field(default_factory=list, max_length=48)
    reference: str | None = Field(default=None, pattern="^[A-Za-z0-9_.:/-]{1,64}$")
    version: Money | None = None
    program_version: Money | None = None
    expected_points: Money | None = None
    acknowledge: bool = False
    order: Conversion | None = None
    credit: Credit | None = None

    @model_validator(mode="after")
    def check_totals(self) -> "Purchase":
        """Require a balanced ticket before taking the writer lock."""
        if self.payments.total() != self.amount or (
            self.items and sum(i.amount for i in self.items) != self.amount
        ):
            raise ValueError("Unbalanced ticket")
        if self.code and (
            self.version is None
            or self.program_version is None
            or self.expected_points is None
        ):
            raise ValueError("Preview required")
        return self


class RequestChange(Counter):
    action: Literal["request"]
    kind: Literal["refund", "void", "reverse", "adjust"]
    target: Identifier
    amount: Signed
    reason: Name
    payments: Payments | None = None


class Decision(Counter):
    action: Literal["approve", "reject"]
    target: Identifier


class Assign(Counter):
    action: Literal["assign"]
    target: Identifier
    enabled: bool


class Activate(Counter):
    action: Literal["activate", "physical"]
    customer_id: Identifier


class ReopenClosure(Counter):
    action: Literal["reopen_closure"]
    customer_id: Identifier
    reason: Name


class Invite(Counter):
    action: Literal["invite"]


class Resume(Counter):
    action: Literal["resume"]
    reason: Name


class Hold(Counter):
    action: Literal["hold"]
    enabled: bool
    reason: Name


class Publish(Counter):
    action: Literal["publish"]
    config: Program
    version: Money
    start: int = Field(default=0, ge=0, le=253402214400)
    draft: bool = False


class Share(Counter):
    action: Literal["share"]
    host_branch_id: Identifier


class Enroll(Counter):
    code: Code
    consent: bool
    segmentation: bool = False


class Join(Enroll):
    action: Literal["join"]
    referrer_id: Identifier | None = None


class Link(Enroll):
    action: Literal["link"]
    host_branch_id: Identifier
    host_customer_id: Identifier


class Unlink(Counter):
    action: Literal["unlink"]
    code: Code
    reason: Name


class LinkPreview(Counter):
    action: Literal["link_preview"]
    host_branch_id: Identifier
    host_customer_id: Identifier


class Segment(Counter):
    action: Literal["segment"]
    code: Code
    segmentation: bool


class Redeem(Counter):
    action: Literal["redeem"]
    code: Code
    reward_id: str = Field(pattern="^[A-Za-z0-9_-]{1,32}$")
    version: Version
    program_version: Version
    authorization: Code


class Use(Counter):
    action: Literal["use"]
    code: Code
    coupon_id: Identifier
    authorization: Code


class Info(Counter):
    action: Literal["overview", "requests", "reconcile", "program"]
    after: Identifier | None = None


class History(Counter):
    action: Literal["history"]
    before: Version | None = None


class Rights(Counter):
    action: Literal["rights"]
    customer_id: Identifier
    before: Version | None = None


class Closures(Counter):
    action: Literal["closures"]
    after: Identifier | None = None


class Status(Counter):
    action: Literal["status"]
    key: str = Field(pattern="^[a-fA-F0-9-]{36}$")


class Account(Counter):
    action: Literal["account"]
    code: Code
    before: Version | None = None


class Preview(Counter):
    action: Literal["preview"]
    code: Code
    amount: Positive
    items: list[Item] = Field(default_factory=list, max_length=48)


class Simulate(Counter):
    action: Literal["simulate"]
    amount: Positive
    config: Program


class Period(Counter):
    days: int = Field(ge=1, le=366, default=30)
    end: str | None = Field(default=None, pattern="^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    currency: Currency | None = None


class Brief(Period):
    action: Literal["brief"]


class Report(Period):
    action: Literal["report", "export"]


class Ranking(Period):
    action: Literal["ranking"]
    sort: Literal[
        "spend",
        "frequency",
        "average",
        "recent",
        "new",
        "inactive",
        "repeat",
        "near",
        "tickets",
    ] = "spend"
    offset: int = Field(default=0, ge=0, le=1000000)
    min_spend: Money = 0
    min_visits: Money = 0
    min_age: Money = 0


Write = Annotated[
    Open
    | Close
    | Cash
    | Purchase
    | RequestChange
    | Decision
    | Assign
    | Activate
    | ReopenClosure
    | Invite
    | Resume
    | Hold
    | Publish
    | Share
    | Join
    | Link
    | Unlink
    | Segment
    | Redeem
    | Use,
    Field(discriminator="action"),
]
Read = Annotated[
    Info
    | Rights
    | History
    | Closures
    | Status
    | Account
    | LinkPreview
    | Preview
    | Simulate
    | Brief
    | Report
    | Ranking,
    Field(discriminator="action"),
]
