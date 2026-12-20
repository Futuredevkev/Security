"""Deterministic local panel, bounded in-memory broker and adapter example."""

import json
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from .contract import METRICS, STATES, Device, JsonPanel, Profile, Signal, Site
from .lab import Lab

SITE = Site(organization="alpha", location="shop", installation="one")


class CounterPanel:
    """Fictional vendor using a counter field instead of sequence."""

    def decode(self, payload: bytes) -> Signal:
        """Normalize a fictional counter without accepting extra fields."""
        body = json.loads(payload)
        if not isinstance(body, dict) or "counter" not in body or "sequence" in body:
            raise ValueError
        body["sequence"] = body.pop("counter")
        return Signal.model_validate(body)


class Broker:
    def __init__(self, lab: Lab):
        self.lab = lab
        self.queue: deque[tuple[str, str, bytes, bool]] = deque()
        self.connected = True

    def publish(
        self, token: str, topic: str, data: bytes, retained: bool = False
    ) -> None:
        """Bound the broker before decoding untrusted messages."""
        if (
            not self.connected
            or len(self.queue) >= 32
            or len(data) > 2048
            or len(token) > 64
            or len(topic) > 140
        ):
            self.lab.loss["broker"] += 1
            raise BufferError
        self.queue.append((token, topic, data, retained))

    def step(self) -> str:
        """Reauthorize a single queued message at consumption."""
        token, topic, data, retained = self.queue.popleft()
        return self.lab.receive(token, topic, data, retained=retained)


class Fixture:
    def __init__(self, path: Path, site: Site = SITE):
        self.now = 1735689600.0
        self.lab = Lab(
            path,
            site,
            lambda: self.now,
            {"json": JsonPanel(), "counter": CounterPanel()},
        )
        self.owner = self.lab.bootstrap()
        self.install = self.lab.grant(self.owner, "tech", "installer", confirm=True)
        self.op = self.lab.grant(self.owner, "desk", "operator", confirm=True)
        self.supervisor = self.lab.grant(self.owner, "lead", "supervisor", confirm=True)
        self.gateway = self.lab.grant(self.owner, "panel", "gateway", confirm=True)
        self.broker = Broker(self.lab)
        self.seq = 0
        for name in ("door", "second", "camera", "other", "yard"):
            profile = Profile(
                protocol="json",
                vendor="lab",
                model="virtual",
                firmware="v1",
                capabilities=frozenset(STATES.keys() | METRICS.keys()),
            )
            self.lab.register(
                self.install,
                name,
                Device(
                    gateway="panel",
                    partition="main",
                    zone="outside" if name == "yard" else "entry",
                    profile=profile,
                ),
                confirm=True,
            )

    def frame(
        self,
        device: str = "door",
        cap: str = "contact",
        state: str | None = "open",
        **fields: Any,
    ) -> bytes:
        """Encode synthetic UTC telemetry."""
        self.seq += 1
        body = dict(
            version=1,
            event=f"e{self.seq}",
            epoch=0,
            sequence=self.seq,
            device=device,
            capability=cap,
            state=state,
            utc=self.now,
            quality="synced",
        )
        return json.dumps(body | fields).encode()

    def send(
        self,
        device: str = "door",
        cap: str = "contact",
        state: str | None = "open",
        *,
        retained: bool = False,
        **fields: Any,
    ) -> str:
        """Publish and consume synchronously."""
        self.broker.publish(
            self.gateway,
            "lab/panel/" + device,
            self.frame(device, cap, state, **fields),
            retained,
        )
        return self.broker.step()


def main() -> None:
    """Run two simulated installations without persistent files."""
    with TemporaryDirectory() as folder:
        for org in ("alpha", "beta"):
            f = Fixture(
                Path(folder) / org, SITE.model_copy(update={"organization": org})
            )
            try:
                f.send()
                f.send("camera", "video", "active")
                f.send("second", "battery", None, value=12, unit="percent")
                print(f.lab.site.key, f.lab.timeline(f.op))
                print(f.lab.tick(available=False))
                f.now += 4
                print(f.lab.tick(available=True))
            finally:
                f.lab.close()


if __name__ == "__main__":
    main()
