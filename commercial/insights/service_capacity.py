"""Aggregate service scenarios, independent of employee and customer records."""

from math import ceil

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..store import Row


class QueueSample(BaseModel):
    """Reviewed station count and observed five-minute queue samples."""

    model_config = ConfigDict(extra="forbid", strict=True)
    end: int = Field(gt=0, lt=2**53)
    stations: int = Field(ge=0, le=100)
    waiting: int = Field(ge=0, le=10000)
    arrivals: list[int] = Field(min_length=3, max_length=12)
    served: list[int] = Field(min_length=3, max_length=12)
    abandoned: list[int] = Field(min_length=3, max_length=12)
    capacity: int | None = Field(default=None, ge=1, le=600)
    target: int = Field(default=5, ge=1, le=60)
    horizon: int = Field(default=15, ge=5, le=60)
    limit: int = Field(default=8, ge=1, le=10000)
    complete: bool = False

    @model_validator(mode="after")
    def validate_counts(self) -> "QueueSample":
        """Reject mismatched series and impossible negative queue history."""
        pending = self.waiting
        for incoming, served, lost in zip(
            self.arrivals[::-1], self.served[::-1], self.abandoned[::-1], strict=True
        ):
            if not all(0 <= n <= 10000 for n in (incoming, served, lost)) or (
                served and not self.stations
            ):
                raise ValueError("Invalid count")
            pending += served + lost - incoming
            if pending < 0:
                raise ValueError("Inconsistent queue")
        return self

    def scenarios(self, now: int) -> list[Row]:
        """Simulate current and extra station under observed demand bounds."""
        if not self.complete or not 0 <= now - self.end <= 300:
            return []
        minutes = len(self.arrivals) * 5
        demand = [
            (a - b) / 5 for a, b in zip(self.arrivals, self.abandoned, strict=True)
        ]
        rate = max(0, sum(demand) / len(demand))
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
            throughput = stations * self.capacity / 60
            future = [
                max(0, self.waiting + (rate - throughput) * i)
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
                    (max(0, bound) + self.waiting / self.target) * 60 / self.capacity
                )
        return rows
