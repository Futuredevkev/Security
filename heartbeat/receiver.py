"""Receive signed heartbeats and tell a person when an installation goes silent.

Runs on another computer, away from the installations, with Python alone. It
listens on loopback, so a reverse proxy has to provide HTTPS.
"""

import argparse
import hashlib
import hmac
import http.client
import json
import logging
import re
import smtplib
import ssl
import threading
import time
from collections.abc import Callable
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

logger = logging.getLogger("heartbeat")

MAX_BODY = 512
MAX_SKEW = 300
SITE = re.compile(r"[a-zA-Z0-9_-]{1,64}")
SIGNATURE = "X-Heartbeat-Signature"
TEXTS = {
    "es": {
        "silent": "Sin señal de {site} desde {since}. Puede ser un corte de luz, de internet o del equipo.",
        "back": "{site} volvió a dar señal.",
    },
    "en": {
        "silent": "No signal from {site} since {since}. Power, internet or the device may be down.",
        "back": "{site} is reporting again.",
    },
}

Json = dict[str, Any]
Notify = Callable[[str], None]


class ConfigError(Exception):
    """The private configuration is missing something."""


class Monitor:
    """Track when each installation last reported and who has to know."""

    def __init__(
        self, config: Json, notify: list[Notify], clock: Callable[[], float] = time.time
    ) -> None:
        self.clock = clock
        self.notify = notify
        self.lock = threading.Lock()
        self.texts = TEXTS[config.get("language", "es")]
        self.grace = int(config.get("silent_after_seconds", 300))
        self.state = Path(config["state_file"])
        self.sites: dict[str, bytes] = {
            name: secret.encode() for name, secret in config["sites"].items()
        }
        if self.grace < 60 or not self.sites:
            raise ConfigError("Use at least one site and 60 seconds of silence")
        for name, secret in self.sites.items():
            if not SITE.fullmatch(name) or len(secret) < 32:
                raise ConfigError(f"Invalid name or short secret: {name}")
        try:
            saved = json.loads(self.state.read_text("utf-8"))
        except FileNotFoundError:
            saved = {}
        now = self.clock()
        self.seen: dict[str, Json] = {}
        for name in self.sites:
            # A site that never reported counts as silent too
            entry = {"sent": 0.0, "seen": None, "silent": False, "told": True}
            entry.update(saved.get(name, {}))
            self.seen[name] = entry
        # Nothing was received while this program was stopped
        self.started = now

    def save(self) -> None:
        """Replace the state in one step, so a power cut cannot truncate it."""
        partial = self.state.with_suffix(".tmp")
        partial.write_text(json.dumps(self.seen), "utf-8")
        partial.replace(self.state)

    def accept(self, body: bytes, signature: str) -> bool:
        """Record one heartbeat if it is authentic and new."""
        try:
            data = json.loads(body)
            site, sent = data["site"], float(data["sent"])
            secret = self.sites[site]
        except (ValueError, KeyError, TypeError):
            return False
        expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), signature.encode()):
            return False
        with self.lock:
            entry = self.seen[site]
            now = self.clock()
            if not abs(now - sent) <= MAX_SKEW or sent <= entry["sent"]:
                logger.warning("Ignored a repeated or badly timed signal from %s", site)
                return False
            entry.update(sent=sent, seen=now)
            if entry["silent"]:
                entry.update(silent=False, told=False)
            self.save()
        return True

    def check(self) -> None:
        """Notice silence, then deliver whatever has not reached anyone yet."""
        with self.lock:
            now = self.clock()
            for entry in self.seen.values():
                last = max(entry["seen"] or 0, self.started)
                if not entry["silent"] and now - last > self.grace:
                    entry.update(silent=True, told=False)
            waiting = [
                (site, entry["silent"], entry["seen"])
                for site, entry in self.seen.items()
                if not entry["told"]
            ]
            if waiting:
                self.save()
        for site, silent, seen in waiting:
            since = (
                time.strftime("%Y-%m-%d %H:%M:%S %z", time.localtime(seen))
                if seen
                else "?"
            )
            text = self.texts["silent" if silent else "back"].format(
                site=site, since=since
            )
            if not self.tell(text):
                continue
            with self.lock:
                # The site may have changed while the message was going out
                if self.seen[site]["silent"] == silent:
                    self.seen[site]["told"] = True
                    self.save()

    def tell(self, text: str) -> bool:
        """Use every channel, and call it delivered when one accepts."""
        delivered = False
        for send in self.notify:
            try:
                send(text)
                delivered = True
            except Exception as exc:
                # Provider errors can contain the token
                logger.error("Notice not delivered (%s)", type(exc).__name__)
        return delivered

    def run(self, stop: threading.Event) -> None:
        """Check until asked to stop."""
        while not stop.wait(10):
            try:
                self.check()
            except Exception as exc:
                logger.error("Check failed (%s)", type(exc).__name__)


def telegram(config: Json) -> Notify:
    """Send through a bot to one chat."""
    if not re.fullmatch(r"[0-9]+:[\w-]+", config["token"]):
        raise ConfigError("Invalid Telegram token")

    def send(text: str) -> None:
        conn = http.client.HTTPSConnection("api.telegram.org", timeout=10)
        try:
            conn.request(
                "POST",
                f"/bot{config['token']}/sendMessage",
                json.dumps({"chat_id": config["chat_id"], "text": text}),
                {"Content-Type": "application/json"},
            )
            if conn.getresponse().status != 200:
                raise OSError("Rejected")
        finally:
            conn.close()

    return send


def email(config: Json) -> Notify:
    """Send through an authenticated mail server with verified TLS."""

    def send(text: str) -> None:
        message = EmailMessage()
        message["Subject"] = text.split(". ")[0]
        message["From"] = config["sender"]
        message["To"] = config["recipient"]
        message.set_content(text)
        context = ssl.create_default_context()
        with smtplib.SMTP(config["host"], config.get("port", 587), timeout=10) as smtp:
            smtp.starttls(context=context)
            smtp.login(config["sender"], config["password"])
            smtp.send_message(message)

    return send


class Handler(BaseHTTPRequestHandler):
    """Answer signed heartbeats and nothing else."""

    timeout = 10
    server_version = "heartbeat"
    sys_version = ""

    def do_POST(self) -> None:
        """Accept one small signed body without explaining refusals."""
        length = self.headers.get("Content-Length", "")
        ok = False
        if (
            self.path == "/heartbeat"
            and re.fullmatch(r"[0-9]{1,3}", length)
            and int(length) <= MAX_BODY
        ):
            monitor = cast("Server", self.server).monitor
            body = self.rfile.read(int(length))
            ok = monitor.accept(body, self.headers.get(SIGNATURE, ""))
        self.send_response(204 if ok else 403)
        self.send_header("Content-Length", "0")
        self.end_headers()
        if not ok:
            self.close_connection = True

    def log_message(self, format: str, *args: object) -> None:
        """Keep addresses out of the log."""


class Server(ThreadingHTTPServer):
    """A loopback server that shares one monitor between requests."""

    daemon_threads = True

    def __init__(self, port: int, monitor: Monitor) -> None:
        self.monitor = monitor
        super().__init__(("127.0.0.1", port), Handler)


def load(path: Path) -> tuple[Json, list[Notify]]:
    """Read the private configuration and prepare its channels."""
    config = json.loads(path.read_text("utf-8"))
    channels = []
    if "telegram" in config:
        channels.append(telegram(config["telegram"]))
    if "email" in config:
        channels.append(email(config["email"]))
    if not channels:
        raise ConfigError("Configure telegram or email")
    return config, channels


def main() -> None:
    """Run the receiver, or send one test notice."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--test", action="store_true", help="send one test notice")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    config, channels = load(args.config)
    monitor = Monitor(config, channels)
    if args.test:
        raise SystemExit(0 if monitor.tell("Test") else 1)
    stop = threading.Event()
    threading.Thread(target=monitor.run, args=(stop,), daemon=True).start()
    server = Server(args.port, monitor)
    logger.info("Watching %d installations", len(monitor.sites))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
