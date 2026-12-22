"""Rolling forecasts from the existing daily sales projection."""

from datetime import date, datetime, timedelta
from fractions import Fraction
from statistics import median
from zoneinfo import ZoneInfo

from ..models import Forecast
from ..store import Row, Store
from . import UNUSABLE_CROSSING_SQL


def evaluate(values: list[int], minimum: int) -> Row:
    """Score a trailing median and last week on identical forward cuts."""
    if not 4 <= minimum <= 10 or not minimum + 2 <= len(values) <= 12:
        raise ValueError("Insufficient weekly observations")
    errors = []
    reference = []
    covered = 0
    for i in range(minimum, len(values)):
        history = values[i - minimum : i]
        actual = values[i]
        errors.append(round(median(history)) - actual)
        reference.append(abs(values[i - 1] - actual))
        covered += min(history) <= actual <= max(history)
    n = len(errors)
    total = sum(map(abs, errors))
    volume = sum(map(abs, values[minimum:]))
    recent = values[-minimum:]
    candidate = round(median(recent))
    baseline_total = sum(reference)
    # Compare before rounding. A tie keeps the last comparable observation.
    selected = total < baseline_total
    return dict(
        recommended=candidate if selected else values[-1],
        selectedMae=round(Fraction(min(total, baseline_total), n)),
        estimate=candidate,
        lowNet=min(recent),
        highNet=max(recent),
        lastNet=values[-1],
        sampleWeeks=len(values),
        cuts=n,
        mae=round(Fraction(total, n)),
        baselineMae=round(Fraction(baseline_total, n)),
        bias=round(Fraction(sum(errors), n)),
        intervalPct=round(100 * covered / n),
        weightedPct=round(Fraction(100 * total, volume)) if volume else None,
        selected=int(selected),
    )


def project(
    store: Store,
    scope: Row,
    currency: str,
    target: date,
    calendar: Forecast,
    out: Row,
    tool: str,
) -> None:
    """Read complete comparable dates only, including reconciled zero days."""
    keys = (scope["org"], scope["branch"])
    sql = store.conn.execute
    zone = ZoneInfo(scope["zone"])
    out.update(currency=currency, source="forecast")
    minimum, hour = calendar.minimum, calendar.hour
    current = calendar.as_of(target)
    if calendar.snapshots and not current:
        out["warnings"].append("insufficientWeeks")
        return
    if (
        target.isoformat() in (current or calendar).excluded
        or sql(
            "SELECT 1 FROM sales_check WHERE organization_id=? AND branch_id=? AND errors>0",
            keys,
        ).fetchone()
    ):
        out["warnings"].append("insufficientWeeks")
        return
    evidence: list[Row] = []
    revision = None
    column = {
        "forecast": "net",
        "entryForecast": "entries",
        "orderForecast": "soldOrders",
    }[tool]
    target_info: Row = dict(day=target.isoformat())
    if current:
        target_info.update(
            calendarIssued=current.issued, scheduleRevision=current.schedule
        )
    if hour is not None:
        target_slot = datetime.combine(target, datetime.min.time(), zone).replace(
            hour=hour
        )
        if target_slot.replace(fold=1).utcoffset() != target_slot.utcoffset():
            out["warnings"].append("insufficientWeeks")
            return
        target_info["hour"] = int(target_slot.timestamp())
    for week in range(1, 13):
        day = target - timedelta(weeks=week)
        snapshot = calendar.as_of(day)
        if current and (not snapshot or snapshot.schedule != current.schedule):
            break
        if day.isoformat() in (snapshot or calendar).excluded:
            continue
        detail: Row = dict(calendarIssued=snapshot.issued) if snapshot else {}
        start, stop = [
            int(datetime.combine(d, datetime.min.time(), zone).timestamp())
            for d in (day, day + timedelta(days=1))
        ]
        if hour is not None:
            if stop - start != 86400:
                continue
            left = start + hour * 3600
            right = left + 3600
            if tool == "entryForecast":
                slots = sql(
                    f"""SELECT f.ts,f.entries,a.rowid,{UNUSABLE_CROSSING_SQL}
                    FROM installations i JOIN flow_bucket f ON f.organization_id=i.organization_id AND f.installation_id=i.id
                    JOIN access_revision a USING(organization_id,installation_id,access_id,version)
                    WHERE i.organization_id=? AND i.branch_id=? AND f.ts>=? AND f.ts<?
                    AND a.calibration=0 AND a.enabled=1 AND a.current=1 ORDER BY f.ts LIMIT 13""",
                    (*keys, left, right),
                ).fetchall()
                if [s[0] for s in slots] != list(range(left, right, 300)):
                    break
                revision = revision or slots[0][2]
                if any(s[2] != revision or s[3] for s in slots):
                    break
                evidence.append(
                    dict(hour=left, entries=sum(s[1] for s in slots), **detail)
                )
                continue
        shifts = sql(
            """SELECT closed,declared,expected,timezone,opened,id FROM sales_shift
            WHERE organization_id=? AND branch_id=? AND currency=? AND opened<? AND (closed IS NULL OR closed>=?) LIMIT 101""",
            (*keys, currency, stop, start),
        ).fetchall()
        if (
            not shifts
            or len(shifts) > 100
            or any(
                s[0] is None
                or s[0] >= stop
                or s[1] != s[2]
                or s[3] != scope["zone"]
                or s[4] < start
                for s in shifts
            )
        ):
            break
        row = sql(
            """SELECT gross,refunds FROM sales_day WHERE organization_id=? AND branch_id=?
                  AND currency=? AND day=?""",
            (*keys, currency, day.isoformat()),
        ).fetchone()
        gross, refunds = (row[0], row[1]) if row else (0, 0)
        daily = gross - refunds
        if hour is not None and not any(s[4] <= left and s[0] >= right for s in shifts):
            break
        marks = ",".join("?" for _ in shifts)
        postings = sql(
            f"""SELECT e.ts,e.amount,o.id,e.timezone,e.shift_id FROM sales_entry e INDEXED BY sales_till
            LEFT JOIN mobile_order o ON o.sale=e.id AND o.org=e.organization_id AND o.branch=e.branch_id AND o.state='sold'
            WHERE e.shift_id IN ({marks}) AND e.organization_id=? AND e.branch_id=? AND e.currency=?
            AND e.day=? AND e.action IN ('purchase','refund','void') LIMIT 2001""",
            (*(s[5] for s in shifts), *keys, currency, day.isoformat()),
        ).fetchall()
        # Reconstruct cash flow by posting date. A later refund changes the
        # ticket's refunded field but must never rewrite an earlier forecast cut.
        bounds = {s[5]: (s[4], s[0]) for s in shifts}
        if (
            len(postings) > 2000
            or sum(max(0, r[1]) for r in postings) != gross
            or sum(max(0, -r[1]) for r in postings) != refunds
            or any(
                r[3] != scope["zone"] or not bounds[r[4]][0] <= r[0] <= bounds[r[4]][1]
                for r in postings
            )
        ):
            break
        if hour is None:
            evidence.append(dict(day=day.isoformat(), net=daily, **detail))
            continue
        value = sum(
            (r[1] if tool == "forecast" else int(r[2] is not None))
            for r in postings
            if left <= r[0] < right
        )
        evidence.append({"hour": left, column: value, **detail})
    if len(evidence) < minimum + 2:
        out["warnings"].append("insufficientWeeks")
        return
    evidence.reverse()
    score = evaluate([r[column] for r in evidence], minimum)
    if not score.pop("selected"):
        out["warnings"].append("keepBaseline")
    if column != "net":
        score = {
            (
                "count_" + k
                if k
                in (
                    "recommended",
                    "selectedMae",
                    "estimate",
                    "lowNet",
                    "highNet",
                    "lastNet",
                    "mae",
                    "baselineMae",
                    "bias",
                )
                else k
            ): v
            for k, v in score.items()
        }
    out["rows"] = [{**target_info, **score}]
    out["evidence"] = evidence
