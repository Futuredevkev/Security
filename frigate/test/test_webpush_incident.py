"""Tests for security incidents sent to registered devices."""

import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import requests
from peewee import SqliteDatabase

from frigate.comms.webpush import WebPushClient
from frigate.models import ReviewSegment

ENDPOINT = "https://push.example.com/device"


class TestIncidentPush(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.enterContext(self.db.bind_ctx([ReviewSegment]))
        self.addCleanup(self.db.close)
        self.db.create_tables([ReviewSegment])
        ReviewSegment.create(
            id="review-1",
            camera="yard",
            start_time=1,
            end_time=2,
            severity="alert",
            thumb_path="x",
            data={"detections": ["event-1"]},
        )
        self.pusher = Mock(subscription_info={"endpoint": ENDPOINT})
        self.pusher.send.return_value = SimpleNamespace(status_code=201)
        self.client = client = WebPushClient.__new__(WebPushClient)
        client.config = SimpleNamespace(cameras={"yard": None, "office": None})
        client.web_pushers = {"ana": [self.pusher]}
        client.user_cameras = {"ana": {"yard"}}
        client.claim_headers = {"https://push.example.com": {}}
        client.claim_lock = threading.Lock()
        client.check_registrations = Mock()
        client.expired_subs = {}
        client.expired_subs_lock = threading.Lock()
        client.incident_reviews = {}

    def deliver(self, user="ana", camera="yard", event="event-1"):
        return self.client.deliver(
            user, camera, "Alert", "Yard", "/incidents?id=1", event
        )

    def test_takes_the_place_of_the_ordinary_alert(self):
        self.assertTrue(self.deliver())
        sent = json.loads(self.pusher.send.call_args.kwargs["data"])
        self.assertEqual(sent["id"], "review-1")
        self.assertEqual(sent["type"], "incident")
        self.assertTrue(self.client._told_as_incident("ana", "review-1"))
        self.assertFalse(self.client._told_as_incident("luis", "review-1"))
        self.assertFalse(self.client._told_as_incident("ana", ""))

    def test_keeps_the_ordinary_alert_when_no_device_accepts(self):
        self.pusher.send.side_effect = requests.ConnectionError()
        self.assertFalse(self.deliver())
        self.pusher.send.side_effect = None
        self.pusher.send.return_value = SimpleNamespace(status_code=410)
        self.assertFalse(self.deliver())
        self.assertEqual(self.client.expired_subs, {"ana": [ENDPOINT]})
        self.assertFalse(self.client._told_as_incident("ana", "review-1"))

    def test_respects_camera_access_and_reports_equipment(self):
        self.assertFalse(self.deliver(camera="office"))
        self.assertFalse(self.deliver(user="nobody"))
        self.pusher.send.assert_not_called()
        self.assertTrue(self.deliver(camera="system", event=""))

    def test_a_database_failure_does_not_stop_the_message(self):
        self.db.drop_tables([ReviewSegment])
        self.assertTrue(self.deliver())


if __name__ == "__main__":
    unittest.main()
