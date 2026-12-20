"""Rolling forecasts from the existing daily sales projection."""

from datetime import date, datetime, timedelta
from fractions import Fraction
from statistics import median
from zoneinfo import ZoneInfo

from ..store import Row, Store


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
    return dict(
        estimate=round(median(recent)),
        lowNet=min(recent),
        highNet=max(recent),
        lastNet=values[-1],
        sampleWeeks=len(values),
        cuts=n,
        mae=round(Fraction(total, n)),
        baselineMae=round(Fraction(sum(reference), n)),
        bias=round(Fraction(sum(errors), n)),
        intervalPct=round(100 * covered / n),
        weightedPct=round(Fraction(100 * total, volume)) if volume else None,
        selected=int(total < sum(reference)),
    )


def project(
    store: Store,
    scope: Row,
    currency: str,
    target: date,
    minimum: int,
    excluded: set[str],
    out: Row,
) -> None:
    """Read complete comparable dates only, including reconciled zero days."""
    keys = (scope["org"], scope["branch"])
    sql = store.conn.execute
    zone = ZoneInfo(scope["zone"])
    out.update(currency=currency, source="forecast")
    if (
        target.isoformat() in excluded
        or sql(
            "SELECT 1 FROM sales_check WHERE organization_id=? AND branch_id=? AND errors>0",
            keys,
        ).fetchone()
    ):
        out["warnings"].append("insufficientWeeks")
        return
    evidence: list[Row] = []
    for week in range(1, 13):
        day = target - timedelta(weeks=week)
        if day.isoformat() in excluded:
            continue
        start, stop = [
            int(datetime.combine(d, datetime.min.time(), zone).timestamp())
            for d in (day, day + timedelta(days=1))
        ]
        shifts = sql(
            """SELECT closed,declared,expected,timezone,opened FROM sales_shift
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
            """SELECT gross-refunds FROM sales_day WHERE organization_id=? AND branch_id=?
                  AND currency=? AND day=?""",
            (*keys, currency, day.isoformat()),
        ).fetchone()
        evidence.append(dict(day=day.isoformat(), net=row[0] if row else 0))
    if len(evidence) < minimum + 2:
        out["warnings"].append("insufficientWeeks")
        return
    evidence.reverse()
    score = evaluate([r["net"] for r in evidence], minimum)
    if not score.pop("selected"):
        out["warnings"].append("keepBaseline")
    out["rows"] = [dict(day=target.isoformat(), **score)]
    out["evidence"] = evidence
