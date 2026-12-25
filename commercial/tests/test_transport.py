"""Rules shared by every external notice channel."""

import ssl
from unittest import TestCase

from commercial.models import ChannelMaturity
from commercial.transport import (
    build_ssl_context,
    decode_json_object,
    is_loopback_host,
    is_trusted_https_url,
    maturity_refusal,
    parse_retry_after,
)


class Transport(TestCase):
    def test_loopback(self) -> None:
        for host in ("localhost", "LOCALHOST.", "127.0.0.1", "127.9.9.9", "::1"):
            self.assertTrue(is_loopback_host(host), host)
        for host in ("", "example.org", "10.0.0.1", "localhost.example.org"):
            self.assertFalse(is_loopback_host(host), host)

    def test_trusted_urls(self) -> None:
        for url in ("https://shop.example.org", "https://shop.example.org:8443/a"):
            self.assertTrue(is_trusted_https_url(url), url)
        for bad in (
            None,
            "",
            "http://shop.example.org",
            "https://user@shop.example.org",
            "https://:secret@shop.example.org",
            "https://shop.example.org/?a=1",
            "https://shop.example.org/#a",
            "https://shop.example.org/\n",
            "https://shop.example.org/a b",
            "https://localhost",
            "https://shop.lan.",
            "https://shop.internal",
            "https://intranet",
            "https://203.0.113.5",
            "https://[2001:db8::1]",
        ):
            self.assertFalse(is_trusted_https_url(bad), bad)

    def test_tls_is_verified(self) -> None:
        context = build_ssl_context(None)
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_retry_after(self) -> None:
        for raw, expected in (
            (None, None),
            ("", None),
            ("-1", None),
            ("²", None),
            ("Wed, 21 Oct 2026 07:28:00 GMT", None),
            ("0", 1),
            (" 90 ", 90),
            ("9" * 5000, 3600),
        ):
            self.assertEqual(parse_retry_after(raw), expected)
        self.assertEqual(parse_retry_after("5", minimum=30, maximum=7200), 30)
        self.assertEqual(parse_retry_after("9999", minimum=30, maximum=7200), 7200)

    def test_json_objects(self) -> None:
        self.assertEqual(decode_json_object(b'{"a": 1}'), {"a": 1})
        for raw in (b"", b"[]", b"null", b"{", b"\xff"):
            self.assertIsNone(decode_json_object(raw))

    def test_maturity(self) -> None:
        cases: tuple[tuple[ChannelMaturity, str, str | None], ...] = (
            ("implemented", "127.0.0.1", "channel_not_tested"),
            ("locally_tested", "127.0.0.1", None),
            ("locally_tested", "api.example.org", "live_egress_not_certified"),
        )
        for maturity, host, expected in cases:
            self.assertEqual(maturity_refusal(maturity, host), expected)
