"""Aggregate service scenarios, independent of employee and customer records."""

from fractions import Fraction
from math import ceil

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..store import Row


class Staffing(BaseModel):
    """Reviewed aggregate availability for a single future hour."""

    model_config = ConfigDict(extra="forbid", strict=True)
    hour: int = Field(gt=0, lt=2**53)
    available_minutes: int = Field(ge=0, le=6000)
    queue_share_pct: int = Field(ge=1, le=100)
    opening_backlog: int = Field(ge=0, le=10000)
    complete: bool = False


class QueueSample(BaseModel):
    """Reviewed station count and observed five-minute queue samples."""

    model_config = ConfigDict(extra="forbid", strict=True)
    end: int = Field(gt=0, lt=2**53)
    stations: int = Field(ge=0, le=100)
    opening_waiting: int | None = Field(default=None, ge=0, le=10000)
    waiting: int = Field(ge=0, le=10000)
    arrivals: list[int] = Field(min_length=3, max_length=12)
    served: list[int] = Field(min_length=3, max_length=12)
    abandoned: list[int] = Field(min_length=3, max_length=12)
    capacity: int | None = Field(default=None, ge=1, le=600)
    target: int = Field(default=5, ge=1, le=60)
    horizon: int = Field(default=15, ge=5, le=60)
    limit: int = Field(default=8, ge=1, le=10000)
    complete: bool = False
    cooldown: int = Field(default=10, ge=5, le=60)
    recovery: int = Field(default=1, ge=1, le=10000)
    staffing: Staffing | None = None
    planned_posts: list[int] | None = Field(default=None, min_length=3, max_length=12)
    open_posts: list[int] | None = Field(default=None, min_length=3, max_length=12)
    waits: list[int] | None = Field(default=None, min_length=3, max_length=12)

    @model_validator(mode="after")
    def validate_counts(self) -> "QueueSample":
        """Reject mismatched series and impossible negative queue history."""
        if (
            self.recovery > self.limit
            or self.waits is not None
            and (
                len(self.waits) != len(self.arrivals)
                or any(not 0 <= w <= 1440 for w in self.waits)
            )
        ):
            raise ValueError("Invalid wait series or recovery band")
        for posts in (self.planned_posts, self.open_posts):
            if posts is not None and (
                len(posts) != len(self.arrivals)
                or any(not 0 <= n <= 100 for n in posts)
            ):
                raise ValueError("Invalid station history")
        if (self.planned_posts is None) != (self.open_posts is None):
            raise ValueError("Incomplete station history")
        pending = self.waiting
        for incoming, served, lost, available in zip(
            self.arrivals[::-1],
            self.served[::-1],
            self.abandoned[::-1],
            (self.open_posts or [self.stations] * len(self.served))[::-1],
            strict=True,
        ):
            if not all(0 <= n <= 10000 for n in (incoming, served, lost)) or (
                served and not available
            ):
                raise ValueError("Invalid count")
            pending += served + lost - incoming
            if pending < 0:
                raise ValueError("Inconsistent queue")
        if self.opening_waiting is not None and pending != self.opening_waiting:
            raise ValueError("Opening queue does not reconcile")
        return self

    def _replay(self, margin: int = 0) -> tuple[Row, set[int]]:
        # Predict one interval ahead before incorporating its arrivals or waits.
        if self.capacity is None:
            return {}, set()
        net = [a - b for a, b in zip(self.arrivals, self.abandoned, strict=True)]
        pending = self.opening_waiting
        if pending is None:
            pending = self.waiting + sum(self.served) - sum(net)
        planned = self.planned_posts or [self.stations] * len(net)
        opened = self.open_posts or planned
        short_minutes = exceeded = short_exceeded = short_slots = evaluated = 0
        active = False
        next_warning = 0
        hit_slots: set[int] = set()
        misses = false = 0
        errors: list[Fraction] = []
        naive: list[Fraction] = []
        for i, incoming in enumerate(net):
            actual = pending + incoming - self.served[i]
            if i >= 2:
                throughput = Fraction(self.capacity * planned[i], 60)
                # Score the recommendation only after seeing actual staffing and waits.
                needed = ceil(
                    (
                        Fraction(max(0, sum(net[:i])), 5 * i)
                        + Fraction(pending, self.target)
                    )
                    * 60
                    / self.capacity
                )
                short_minutes += 5 * max(0, planned[i] - opened[i])
                if self.waits is not None:
                    evaluated += 1
                    short = opened[i] < needed
                    over = self.waits[i] > self.target
                    short_slots += int(short)
                    exceeded += int(over)
                    short_exceeded += int(short and over)
                estimate = max(
                    Fraction(0), pending + Fraction(sum(net[:i]), i) - throughput * 5
                )
                if self.waits is not None and throughput:
                    errors.append(abs(estimate / throughput - self.waits[i]))
                    naive.append(abs(pending / throughput - self.waits[i]))
                if pending <= self.limit - self.recovery:
                    active = False
                warning = (
                    not active
                    and i * 5 >= next_warning
                    and pending <= self.limit
                    and self.limit + margin < estimate
                )
                crossing = pending <= self.limit < actual
                if warning and crossing:
                    hit_slots.add(i)
                false += int(warning and not crossing)
                misses += int(crossing and not warning)
                if warning:
                    active = True
                    next_warning = i * 5 + self.cooldown
            pending = actual
        hits = len(hit_slots)
        metrics = dict(
            **(
                dict(
                    absentPostMinutes=short_minutes,
                    waitChecks=evaluated,
                    belowRange=short_slots if evaluated else None,
                    overTarget=exceeded if evaluated else None,
                    shortOverTarget=short_exceeded if evaluated else None,
                )
                if self.open_posts is not None
                else {}
            ),
            replayHits=hits,
            replayFalse=false,
            replayMissed=misses,
            replayMinutes=(len(net) - 2) * 5,
            leadMinutes=5 if hits else None,
            precisionPct=round(100 * hits / (hits + false)) if hits + false else None,
            sensitivityPct=round(100 * hits / (hits + misses))
            if hits + misses
            else None,
            falsePerHour=round(false * 12 / (len(net) - 2)),
            waitMae=round(sum(errors) / len(errors)) if errors else None,
            naiveWaitMae=round(sum(naive) / len(naive)) if naive else None,
        )
        return metrics, hit_slots

    def staffing_range(self, now: int, demand: Row) -> Row:
        """Convert verified entry bounds into station hours without assigning people."""
        shift = self.staffing
        capacity = self.capacity
        if not (
            shift
            and shift.complete
            and capacity
            and self.complete
            and 0 <= now - self.end <= 300
            and demand["hour"] == shift.hour
        ):
            return {}
        center = demand["count_recommended"]
        error = demand["count_selectedMae"]
        low = min(demand["count_lowNet"], max(0, center - error))
        high = max(demand["count_highNet"], center + error)

        def needed(entries: int) -> int:
            return ceil(
                (
                    Fraction(entries * shift.queue_share_pct, 100)
                    + Fraction(shift.opening_backlog * 60, self.target)
                )
                / capacity
            )

        return dict(
            hour=shift.hour,
            **{
                key: demand[key]
                for key in ("calendarIssued", "scheduleRevision")
                if key in demand
            },
            count_recommended=center,
            count_selectedMae=error,
            queueSharePct=shift.queue_share_pct,
            startingQueue=shift.opening_backlog,
            availableMinutes=shift.available_minutes,
            lowPosts=needed(low),
            highPosts=needed(high),
            missingMinutes=max(0, needed(high) * 60 - shift.available_minutes),
        )

    def scenarios(self, now: int) -> list[Row]:
        """Simulate current and extra station under observed demand bounds."""
        if not self.complete or not 0 <= now - self.end <= 300:
            return []
        minutes = len(self.arrivals) * 5
        # Keep counts integral until the final rounding. A binary approximation
        # at the queue limit can otherwise create a spurious extra minute.
        demand = [a - b for a, b in zip(self.arrivals, self.abandoned, strict=True)]
        rate = Fraction(max(0, sum(demand)), minutes)
        rows: list[Row] = []
        for stations in (self.stations, self.stations + 1):
            row: Row = dict(
                first=self.end - minutes,
                stop=self.end,
                stations=stations,
                waiting=self.waiting,
                arriving=sum(self.arrivals),
                served=sum(self.served),
                abandoned=sum(self.abandoned),
                horizon=self.horizon,
                queueLimit=self.limit,
                targetMinutes=self.target,
            )
            rows.append(row)
            if self.capacity is None:
                continue
            throughput = Fraction(stations * self.capacity, 60)
            future = [
                max(Fraction(0), self.waiting + (rate - throughput) * i)
                for i in range(1, self.horizon + 1)
            ]
            over = [i for i, n in enumerate(future, 1) if n > self.limit]
            row.update(
                capacityHour=self.capacity,
                queueEnd=ceil(future[-1]),
                overMinutes=len(over),
                firstOver=over[0] if over else None,
                waitMinutes=ceil(future[-1] / throughput) if throughput else None,
            )
            for key, bound in (
                ("minStations", min(demand)),
                ("maxStations", max(demand)),
            ):
                # Require stable throughput and clear initial backlog within target.
                row[key] = ceil(
                    (Fraction(max(0, bound), 5) + Fraction(self.waiting, self.target))
                    * 60
                    / self.capacity
                )
        reference, reference_hits = self._replay()
        rows[0].update(reference)
        if reference and self.opening_waiting is not None:
            candidate, trial_hits = self._replay(self.recovery)
            rows[0].update(
                trialMargin=self.recovery,
                trialFalse=candidate["replayFalse"],
                trialHits=candidate["replayHits"],
                trialMissed=candidate["replayMissed"],
                trialFalsePerHour=candidate["falsePerHour"],
                trialPrecisionPct=candidate["precisionPct"],
                trialSensitivityPct=candidate["sensitivityPct"],
                trialImproved=int(
                    candidate["replayHits"]
                    # Equal totals can conceal a newly missed peak during cooldown.
                    and reference_hits <= trial_hits
                    and candidate["replayFalse"] < reference["replayFalse"]
                ),
            )
        return rows
