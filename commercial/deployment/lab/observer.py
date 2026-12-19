"""Rehearse the commercial observer on an isolated loopback broker."""

import json
import time
import unittest
from uuid import uuid4

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

from commercial.insights.limits import Limits
from commercial.mqtt import MqttSettings
from commercial.tests.test_api import ROOT, AdministrationFixture


class Lab(AdministrationFixture):
    def test_crossings(self) -> None:
        """Check live delivery, duplicate handling and authoritative counts."""
        device = self.change("installations", name="Lab", branch_id=self.branch())["id"]
        source = MqttSettings.model_validate(
            dict(
                organization_id=self.org,
                installation_id=device,
                host="127.0.0.1",
                port=31883,
                tls=False,
                topic_prefix="fixture",
                cameras=["a", "b"],
                username="fixture",
                password=self.token,
            )
        )
        client = self.login(
            settings=self.settings.model_copy(
                update=dict(mqtt=source, insights=Limits())
            )
        )
        self.change("integration", client=client, enabled=True)
        for camera in source.cameras:
            result = client.post(
                ROOT + "insights/access",
                headers={"Idempotency-Key": str(uuid4())},
                json=dict(
                    installation_id=device,
                    version=0,
                    name=camera,
                    camera=camera,
                    outside="A",
                    inside="B",
                    enabled=True,
                    calibration=False,
                ),
            )
            self.assertEqual(result.status_code, 200, result.text)
        for _ in range(50):
            if client.get(ROOT + "health").json()["mqtt"]["state"] == "online":
                break
            time.sleep(0.2)
        else:
            self.fail("Observer offline")
        publisher = mqtt.Client(CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5)
        publisher.connect(source.host, source.port)
        publisher.loop_start()
        self.addCleanup(publisher.loop_stop)
        self.addCleanup(publisher.disconnect)
        for zone in "ABBA":
            for camera in source.cameras:
                frame = dict(
                    camera=camera,
                    id="demo-" + camera,
                    label="person",
                    frame_time=time.time(),
                    false_positive=False,
                    current_zones=[zone],
                )
                payload = json.dumps(dict(type="update", before=frame, after=frame))
                for _ in range(2):
                    delivery = publisher.publish("fixture/events", payload, qos=1)
                    delivery.wait_for_publish(timeout=3)
                    self.assertTrue(delivery.is_published())
            time.sleep(1)
        time.sleep(3)
        status = client.get(ROOT + "health").json()["mqtt"]
        report = client.get(ROOT + "insights?installation_id=" + device).json()[
            "summary"
        ]
        print(
            {
                key: status[key]
                for key in ("projected", "duplicates", "dropped", "failures")
            },
            report,
        )
        self.assertEqual(
            [status[k] for k in ("projected", "duplicates", "dropped", "failures")],
            [8, 8, 0, 0],
        )
        self.assertEqual([report[k] for k in ("entries", "exits", "visits")], [2, 2, 2])


if __name__ == "__main__":
    unittest.main()
