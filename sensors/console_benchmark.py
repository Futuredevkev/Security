"""Measure local dispatcher and console costs with synthetic inputs on Linux."""

import json
import sys
from time import perf_counter, process_time

from frigate.test.test_sensor_console import TestSensorConsole


def measure(enabled: bool) -> None:
    """Compare identical motion edges with and without the optional bridge."""
    if sys.platform != "linux":
        raise RuntimeError("Run in the Linux test image")
    import resource

    fixture = TestSensorConsole()
    fixture.setUp()
    try:
        fixture.svc.stop()
        fixture.root = fixture.root / "measurement"
        fixture.root.mkdir()
        (fixture.root / "sensors.json").write_bytes(fixture.file.read_bytes())
        fixture.start(enabled)
        service = fixture.svc
        if bool(service.sensors) != enabled:
            raise RuntimeError("Unexpected integration state")
        samples = []
        cpu = process_time()
        for n in range(200):
            fixture.now += 1
            start = perf_counter()
            service.publish("front/motion", "ON" if n % 2 == 0 else "OFF")
            service.consume()
            if service.sensors:
                service.sensors.work()
            samples.append(1000 * (perf_counter() - start))
        elapsed = process_time() - cpu
        size = sum(p.stat().st_size for p in fixture.root.glob("*.db*"))
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        report: dict[str, object] = {
            "enabled": enabled,
            "cpu_seconds": elapsed,
            "db_bytes": size,
            "peak_kib": peak,
        }
        for name in ("edge_ms", "status_ms"):
            if name == "status_ms":
                if not enabled:
                    break
                samples = []
                for _ in range(100):
                    start = perf_counter()
                    response = fixture.client.get("/sensor-console/west/status")
                    samples.append(1000 * (perf_counter() - start))
                    response.raise_for_status()
                    if (
                        len(response.json()["timeline"]) != 200
                        or response.json()["loss"]
                    ):
                        raise RuntimeError("Coverage lost")
            samples.sort()
            report[name] = [
                round(samples[len(samples) * p // 100 - 1], 3) for p in (50, 95, 99)
            ]
        print(json.dumps(report))
    finally:
        fixture.tearDown()
        fixture.doCleanups()


if __name__ == "__main__":
    measure(sys.argv[1] == "on")
