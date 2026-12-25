"""Anonymous floods must not lock out known devices or open sessions."""

import threading
import unittest
from unittest.mock import patch

from commercial.service import Refusal
from commercial.tests.test_api import ORIGIN, PASSWORD, ROOT, AdministrationFixture
from commercial.tests.test_portal import LOGIN, PORTAL, PortalFixture
from commercial.throttle import DEVICE_SECONDS, PasswordGate

DEVICE = "__Host-commercial-device"


class Gate(unittest.TestCase):
    def setUp(self) -> None:
        self.gate = PasswordGate(b"s" * 32, "test", 30)

    def attempt(self, account: str, cookie: str = "") -> bool:
        """Report whether one attempt was admitted."""
        try:
            with self.gate.login(account, cookie):
                return True
        except Refusal as exc:
            self.assertEqual((exc.status, exc.code), (429, "rate_limited"))
            return False

    def test_one_account_cannot_use_up_the_others(self) -> None:
        self.assertEqual(sum(self.attempt("victim") for _ in range(40)), 10)
        self.assertTrue(self.attempt("other"))

    def test_known_device_survives_an_anonymous_flood(self) -> None:
        cookie = self.gate.remember("owner", "")
        self.assertEqual(sum(self.attempt(f"guess{n}") for n in range(60)), 30)
        self.assertFalse(self.attempt("owner"))
        self.assertTrue(self.attempt("owner", cookie))
        with self.gate.session("owner-id"):
            pass
        # The known lane is still bounded.
        self.assertEqual(sum(self.attempt("owner", cookie) for _ in range(20)), 9)

    def test_cookie_only_vouches_for_its_accounts(self) -> None:
        cookie = self.gate.remember("a", "")
        shared = self.gate.remember("b", cookie)
        for n in range(30):
            self.attempt(f"guess{n}")
        other = PasswordGate(b"x" * 32, "test", 30).remember("a", "")
        portal = PasswordGate(b"s" * 32, "portal", 30).remember("a", "")
        forged = cookie[:-1] + ("0" if cookie[-1] != "0" else "1")
        for bad in (other, portal, forged, "~~", "1.2", "é.x.y", "9" * 5000):
            self.assertFalse(self.attempt("a", bad), bad[:20])
        self.assertFalse(self.attempt("c", shared))
        self.assertTrue(self.attempt("a", shared))
        self.assertTrue(self.attempt("b", shared))

    def test_cookie_is_bounded_anonymous_and_expires(self) -> None:
        cookie = ""
        for n in range(20):
            cookie = self.gate.remember(f"cashier{n % 12}", cookie)
        self.assertEqual(len(cookie.split("~")), 8)
        self.assertLess(len(cookie), 1024)
        self.assertNotIn("cashier", cookie)
        again = self.gate.remember("cashier7", cookie)
        self.assertEqual(len(again.split("~")), 8)
        for n in range(30):
            self.attempt(f"guess{n}")
        with patch("commercial.throttle.time.time", return_value=4102444800):
            self.assertFalse(self.attempt("cashier7", again))
        self.assertGreater(DEVICE_SECONDS, 0)

    def test_anonymous_work_cannot_hold_the_known_lane(self) -> None:
        cookie = self.gate.remember("owner", "")
        with self.gate.login("x"), self.gate.login("y"):
            self.assertFalse(self.attempt("z"))
            self.assertTrue(self.attempt("owner", cookie))

    def test_busy_known_lane_waits_then_refuses(self) -> None:
        cookie = self.gate.remember("owner", "")
        with patch("commercial.throttle._KNOWN_WAIT_SECONDS", 0.05):
            with self.gate.session("someone"):
                self.assertFalse(self.attempt("owner", cookie))
        entered, release = threading.Event(), threading.Event()

        def hold() -> None:
            with self.gate.session("someone"):
                entered.set()
                release.wait(5)

        worker = threading.Thread(target=hold)
        worker.start()
        entered.wait(5)
        threading.Timer(0.05, release.set).start()
        self.assertTrue(self.attempt("owner", cookie))
        worker.join(5)


class StaffFlood(AdministrationFixture):
    def test_owner_keeps_working_during_a_flood(self) -> None:
        body = {
            "username": "owner",
            "organization_id": self.org,
            "password": PASSWORD,
        }
        self.assertIn(DEVICE, self.client.cookies)
        device = self.client.cookies[DEVICE]
        self.assertNotIn("owner", device)
        # A bare visitor shares the same process but holds no device cookie.
        flood = {"Origin": ORIGIN, "Cookie": "none=1"}
        codes = [
            self.client.post(
                ROOT + "login",
                json={**body, "username": f"guess{n}", "password": "wrong password"},
                headers=flood,
            ).status_code
            for n in range(40)
        ]
        self.assertIn(429, codes)
        self.assertEqual(
            self.client.post(ROOT + "login", json=body, headers=flood).status_code, 429
        )
        self.change(
            "users",
            username="desk",
            password=PASSWORD,
            role="admin",
            branch_id=None,
        )
        self.client.post(ROOT + "logout")
        self.assertIn(DEVICE, self.client.cookies)
        response = self.client.post(ROOT + "login", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("Max-Age=15552000", response.headers["set-cookie"])
        # The device cookie never opens a session by itself.
        self.client.cookies.clear()
        self.client.cookies.set(DEVICE, device, domain="store.test")
        self.assertEqual(self.client.get(ROOT + "me").status_code, 401)


class PortalFlood(PortalFixture):
    def test_member_keeps_working_during_a_flood(self) -> None:
        self.enroll()
        flood = {"Origin": PORTAL, "Cookie": "none=1"}
        codes = [
            self.portal.post(
                ROOT + "login",
                json={"number": f"{n:016X}", "password": "wrong password 1"},
                headers=flood,
            ).status_code
            for n in range(40)
        ]
        self.assertIn(429, codes)
        blocked = self.portal.post(ROOT + "login", json=LOGIN, headers=flood)
        self.assertEqual(blocked.status_code, 429)
        response = self.portal.post(ROOT + "login", json=LOGIN)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn(LOGIN["number"], self.portal.cookies["__Host-customer-device"])
