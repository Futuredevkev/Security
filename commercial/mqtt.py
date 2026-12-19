"""Read-only MQTT 5 ingestion of scoped Frigate person observations."""

import hashlib
import json
import queue
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Literal, Self
from uuid import uuid4

import paho.mqtt.client as mqtt
from paho.mqtt import MQTTException
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

_Identifier = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
_Name = Annotated[
    str, Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
]


class MqttSettings(BaseModel):
    """One explicitly authorized event source. Omit this block to disable it."""

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )

    organization_id: _Identifier
    installation_id: _Identifier
    host: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9.:-]+$")
    port: int = Field(default=8883, ge=1, le=65535)
    tls: bool = True
    ca_file: str | None = Field(default=None, min_length=1, max_length=4096)
    username: _Name
    password: SecretStr = Field(min_length=1, max_length=512, exclude=True, repr=False)
    topic_prefix: str = Field(max_length=256, pattern=r"^[\w.-]+(/[\w.-]+)*$")
    cameras: list[_Name] = Field(min_length=1, max_length=512)
    mapping_revision: int = Field(default=1, ge=1, lt=2**63)
    payload_bytes: int = Field(default=65536, ge=512, le=262144)
    queue_size: int = Field(default=256, ge=1, le=1024)
    dedup_size: int = Field(default=2048, ge=1, le=65536)

    @model_validator(mode="after")
    def check_source(self) -> Self:
        """Keep credentials on loopback or a verified TLS connection."""
        if not self.tls and (
            self.ca_file is not None or self.host not in {"127.0.0.1", "::1"}
        ):
            raise ValueError("Plain MQTT requires a loopback IP and no CA file")
        if len(set(self.cameras)) != len(self.cameras):
            raise ValueError("Duplicate camera")
        return self


class _Frame(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    camera: _Name
    id: _Name
    label: _Name
    frame_time: float = Field(gt=0, lt=253402300800)
    false_positive: bool
    current_zones: list[_Name] = Field(max_length=64)


class _Envelope(BaseModel):
    model_config = ConfigDict(strict=True)
    # The upstream contract has no explicit version today.
    version: int = Field(default=1, ge=1, le=1)
    type: Literal["new", "update", "end"]
    before: _Frame
    after: _Frame


@dataclass(frozen=True, slots=True)
class Observation:
    """Minimal versioned value allowed to cross the adapter boundary."""

    organization_id: str
    installation_id: str
    mapping_revision: int
    camera: str
    track_id: str
    label: str
    frame_time: float
    false_positive: bool
    current_zones: tuple[str, ...]
    event_type: str
    received_at: float = field(compare=False)
    version: int = 1


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return obj


def project(
    payload: bytes | bytearray, settings: MqttSettings, received_at: float
) -> Observation | None:
    """Validate both snapshots, discard unrelated tracks and strip private fields."""
    if len(payload) > settings.payload_bytes:
        raise ValueError("Payload too large")
    value = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_fields)
    event = _Envelope.model_validate(value)
    before, after = event.before, event.after
    if (before.camera, before.id) != (after.camera, after.id):
        raise ValueError("Mismatched track")
    if after.camera not in settings.cameras or after.label != "person":
        return None
    return Observation(
        organization_id=settings.organization_id,
        installation_id=settings.installation_id,
        mapping_revision=settings.mapping_revision,
        camera=after.camera,
        track_id=after.id,
        label=after.label,
        frame_time=after.frame_time,
        false_positive=after.false_positive,
        current_zones=tuple(sorted(set(after.current_zones))),
        event_type=event.type,
        received_at=received_at,
    )


class Adapter:
    """Consume one broker source, recording only bounded process-local diagnostics."""

    def __init__(self, settings: MqttSettings):
        self.sink: Callable[[Observation | None, bool], None] | None = None
        self._settings = settings
        self.poll_seconds = 0.2
        self._topic = settings.topic_prefix + "/events"
        self._inbox: queue.Queue[tuple[int, Observation]] = queue.Queue(
            settings.queue_size
        )
        self._generation = 0
        self._consumed_generation = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._state = "stopped"
        self._counts = dict.fromkeys(
            (
                "projected",
                "duplicates",
                "filtered",
                "rejected",
                "dropped",
                "outages",
                "failures",
            ),
            0,
        )
        self._gap_since: float | None = None
        self._last_gap_end: float | None = None
        self._last_loss_at: float | None = None
        self._last_received_at: float | None = None
        self._lag: float | None = None
        self._subscription: int | None = None

    def status(self) -> dict[str, object]:
        """Expose counters and UTC epoch timestamps without source identifiers."""
        with self._lock:
            return {
                **self._counts,
                "state": self._state,
                "queue_depth": self._inbox.qsize(),
                "loss_pending": self._generation != self._consumed_generation,
                "gap_since": self._gap_since,
                "last_gap_end": self._last_gap_end,
                "last_loss_at": self._last_loss_at,
                "last_received_at": self._last_received_at,
                "lag_seconds": self._lag,
            }

    def _transition(self, state: str) -> None:
        with self._lock:
            if self._stop.is_set() and state != "stopped":
                return
            if state == "online":
                if self._gap_since is not None:
                    self._last_gap_end = time.time()
                    self._gap_since = None
            elif state != "stopped" and self._gap_since is None:
                self._gap_since = time.time()
                if self._state == "online":
                    self._counts["outages"] += 1
                    self._generation += 1
            self._state = state

    def _record(self, key: str) -> None:
        with self._lock:
            self._counts[key] += 1
            if key == "rejected":
                self._last_loss_at = time.time()
                self._generation += 1

    def _message(
        self, client: mqtt.Client, userdata: object, message: mqtt.MQTTMessage
    ) -> None:
        if self._stop.is_set():
            return
        received = time.time()
        try:
            if message.retain or message.topic != self._topic:
                raise ValueError("Unexpected delivery")
            observation = project(message.payload, self._settings, received)
        except (ValueError, RecursionError, OverflowError):
            self._record("rejected")
            return
        if observation is None:
            self._record("filtered")
            return
        # Serialize the last enqueue with shutdown so a late callback cannot
        # leave a projected observation behind after the consumer exits.
        with self._lock:
            if self._stop.is_set():
                return
            try:
                self._inbox.put_nowait((self._generation, observation))
            except queue.Full:
                self._counts["dropped"] += 1
                self._last_loss_at = received
                self._generation += 1

    def _consume(self) -> None:
        seen: OrderedDict[bytes, None] = OrderedDict()
        while not self._stop.is_set() or not self._inbox.empty():
            try:
                generation, obs = self._inbox.get(timeout=self.poll_seconds)
            except queue.Empty:
                generation, obs = -1, None
            with self._lock:
                current = self._generation
                loss = current != self._consumed_generation
                # The first observation after a loss signal might still be
                # queued from before the break. Never rearm from that backlog.
                if self.sink and obs is not None and generation != current:
                    self._counts["dropped"] += 1
                    obs = None
            if self.sink and (obs is None or loss):
                self.sink(None, loss)
            if loss:
                with self._lock:
                    self._consumed_generation = current
            if obs is None:
                continue
            key = hashlib.sha256(
                repr(
                    (
                        obs.camera,
                        obs.track_id,
                        obs.frame_time,
                        obs.event_type,
                        obs.false_positive,
                        obs.current_zones,
                    )
                ).encode()
            ).digest()
            if key in seen:
                if self.sink:
                    self.sink(None, False)
                self._record("duplicates")
                continue
            if self.sink:
                self.sink(obs, False)
            seen[key] = None
            if len(seen) > self._settings.dedup_size:
                seen.popitem(last=False)
            with self._lock:
                self._counts["projected"] += 1
                self._last_received_at = obs.received_at
                self._lag = max(0.0, obs.received_at - obs.frame_time)

    def _connected(
        self,
        client: mqtt.Client,
        userdata: object,
        flags: mqtt.ConnectFlags,
        reason: ReasonCode,
        properties: Properties | None,
    ) -> None:
        if self._stop.is_set():
            return
        if reason.is_failure:
            self._transition("denied")
            return
        self._transition("subscribing")
        rc, self._subscription = client.subscribe(self._topic, qos=1)
        if rc != mqtt.MQTT_ERR_SUCCESS:
            self._transition("disconnected")

    def _subscribed(
        self,
        client: mqtt.Client,
        userdata: object,
        mid: int,
        reasons: list[ReasonCode],
        properties: Properties | None,
    ) -> None:
        granted = (
            mid == self._subscription
            and len(reasons) == 1
            and not reasons[0].is_failure
        )
        self._transition("online" if granted else "denied")

    def _network(self, client: mqtt.Client) -> None:
        settings = self._settings
        props = Properties(PacketTypes.CONNECT)  # type: ignore[no-untyped-call]
        # Enforce a wire limit at a compliant MQTT 5 broker before Paho buffers the packet.
        props.MaximumPacketSize = settings.payload_bytes + 2048
        delay = 1
        while not self._stop.is_set():
            self._transition("connecting")
            try:
                client.connect(
                    settings.host, settings.port, keepalive=15, properties=props
                )
                deadline = time.monotonic() + 10
                while not self._stop.is_set():
                    if client.loop(timeout=0.2) != mqtt.MQTT_ERR_SUCCESS:
                        break
                    if self._state == "online":
                        delay = 1
                    elif (
                        self._state in {"denied", "disconnected"}
                        or time.monotonic() > deadline
                    ):
                        break
            except (OSError, ValueError, MQTTException):
                # Exceptions can contain broker or payload data. Never log their text.
                pass
            finally:
                client.disconnect()
            if self._stop.is_set():
                break
            if self._state != "denied":
                self._transition("disconnected")
            self._record("failures")
            self._stop.wait(delay)
            delay = min(60, delay * 2)

    def start(self) -> None:
        """Start bounded background workers without waiting for a broker."""
        if self._threads or self._stop.is_set():
            raise RuntimeError("Adapter instances are single-use")
        settings = self._settings
        client = mqtt.Client(
            CallbackAPIVersion.VERSION2,
            client_id=uuid4().hex,
            protocol=mqtt.MQTTv5,
            reconnect_on_failure=False,
        )
        client.connect_timeout = 2
        client.username_pw_set(settings.username, settings.password.get_secret_value())
        if settings.tls:
            client.tls_set(ca_certs=settings.ca_file)
        client.on_connect = self._connected
        client.on_subscribe = self._subscribed
        client.on_message = self._message
        self._transition("connecting")
        self._threads = [
            threading.Thread(
                target=self._network, args=(client,), daemon=True, name="commerce-mqtt"
            ),
            threading.Thread(
                target=self._consume, daemon=True, name="commerce-observations"
            ),
        ]
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        """End this adapter instance within a fixed shutdown budget."""
        with self._lock:
            self._stop.set()
        deadline = time.monotonic() + 3
        for thread in self._threads:
            thread.join(max(0, deadline - time.monotonic()))
        self._transition("stopped")
