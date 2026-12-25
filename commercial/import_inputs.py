"""Small, synthetic POS v1 adapters. Never execute spreadsheet content."""

import base64
import csv
import io
import re
import time
import zipfile
import zlib
from typing import Literal
from xml.etree import ElementTree as ET

from pydantic import Field

from .models import Identifier, Input
from .sales_inputs import Currency, Payments, Purchase
from .service import Refusal

_FIELDS = ["reference", "amount", "channel", "currency"]
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


class Source(Input):
    kind: Literal["csv", "xlsx", "ocr", "pos-v1"]
    payload: str = Field(min_length=1, max_length=7400)


class Command(Input):
    branch_id: Identifier
    register_id: Identifier
    action: Literal[
        "preview", "approve", "status", "sync", "offline", "resolve", "retry"
    ]
    source: Source | None = None
    token: str = Field(default="", max_length=128)
    revision: int = Field(default=0, ge=0, le=10**9)


class Ticket(Input):
    reference: str = Field(pattern="^[A-Za-z0-9_.:/-]{1,64}$")
    amount: int = Field(gt=0, le=10**11)
    channel: Literal["cash", "card", "transfer", "other"]
    currency: Currency
    seller: str | None = Field(default=None, pattern="^[A-Za-z0-9_.-]{1,32}$")
    occurred: int | None = Field(default=None, ge=1, le=253402214400)

    def purchase(self, cmd: Command) -> Purchase:
        """Route normalized tickets through the ordinary register controls."""
        return Purchase(
            action="purchase",
            branch_id=cmd.branch_id,
            register_id=cmd.register_id,
            amount=self.amount,
            reference=self.reference,
            payments=Payments.model_validate({self.channel: self.amount}),
        )


class Delivery(Input):
    version: Literal["pos-v1"]
    tickets: list[Ticket] = Field(min_length=1, max_length=50)


def _xlsx(data: str) -> list[list[str]]:
    # Accept a single rectangular, literal worksheet only.
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(data, validate=True))) as book:
        names = book.namelist()
        if (
            len(names) > 32
            or len(set(names)) != len(names)
            or sum(i.file_size for i in book.infolist()) > 131072
            or [n for n in names if re.fullmatch(r"xl/worksheets/[^/]+\.xml", n)]
            != ["xl/worksheets/sheet1.xml"]
        ):
            raise ValueError

        def xml(name: str) -> ET.Element:
            info = book.getinfo(name)
            if info.compress_type not in (0, 8) or info.flag_bits & 1:
                raise ValueError
            raw = book.read(info).decode("utf-8-sig")
            if "<!" in raw or "\0" in raw:
                raise ValueError
            return ET.fromstring(raw)

        shared = []
        if "xl/sharedStrings.xml" in names:
            shared = [
                item.findtext(_NS + "t", "") for item in xml("xl/sharedStrings.xml")
            ]
        sheet = xml("xl/worksheets/sheet1.xml")
        grid = []
        for n, row in enumerate(sheet.findall(f"{_NS}sheetData/{_NS}row"), 1):
            if n > 51 or len(row) != 4:
                raise ValueError
            values = []
            for col, cell in zip("ABCD", row):
                kind = cell.get("t", "n")
                if (
                    cell.get("r") != f"{col}{n}"
                    or cell.find(_NS + "f") is not None
                    or kind not in ("s", "inlineStr", "n", "str")
                ):
                    raise ValueError
                value = cell.findtext(
                    f"{_NS}is/{_NS}t" if kind == "inlineStr" else _NS + "v", ""
                )
                if kind == "s":
                    if not value.isdecimal():
                        raise ValueError
                    value = shared[int(value)]
                values.append(value)
            grid.append(values)
        return grid


def parse(source: Source) -> tuple[list[str], list[Ticket]]:
    """Return the source mapping and typed preview before acquiring the writer."""
    start = time.monotonic()
    try:
        if source.kind == "pos-v1":
            return _FIELDS, Delivery.model_validate_json(source.payload).tickets
        if source.kind == "ocr":
            pairs = [line.split("=", 1) for line in source.payload.splitlines()]
            grid = [[p[0] for p in pairs], [p[1] for p in pairs]]
        elif source.kind == "csv":
            grid = list(
                csv.reader(io.StringIO(source.payload.lstrip("\ufeff")), strict=True)
            )
        else:
            grid = _xlsx(source.payload)
        header = grid.pop(0)
        if sorted(header) != sorted(_FIELDS) or not 1 <= len(grid) <= 50:
            raise ValueError
        tickets = []
        for number, row in enumerate(grid, 2):
            try:
                fields = dict(zip(header, row, strict=True))
                if not re.fullmatch("[0-9]{1,12}", fields["amount"]):
                    raise ValueError
                tickets.append(
                    Ticket.model_validate({**fields, "amount": int(fields["amount"])})
                )
            except ValueError as exc:
                raise Refusal(422, f"invalid_row_{number}") from exc
        if time.monotonic() - start > 1:
            raise ValueError
        return header, tickets
    except (
        ValueError,
        IndexError,
        KeyError,
        zipfile.BadZipFile,
        ET.ParseError,
        csv.Error,
        OverflowError,
        EOFError,
        NotImplementedError,
        zlib.error,
    ) as exc:
        raise Refusal(422, "invalid_input") from exc
