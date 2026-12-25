"""Receive signed delivery results and opt-outs from message providers.

Optional third process. Without it, SMS results are still polled and nothing
has to be reachable from the internet.
"""

import argparse
import hmac
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qsl

import uvicorn
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import ValidationError

from . import reward_notices, reward_sms, reward_whatsapp
from .db import DatabaseBusy, InvalidDatabase
from .models import Settings
from .requests import error_response, read_bounded_body
from .reward_sms import MAX_CALLBACK_BYTES
from .service import Refusal, Service
from .store import Row

SMS_STATUS = "/callbacks/sms/status"
SMS_MESSAGES = "/callbacks/sms/messages"
WHATSAPP = "/callbacks/whatsapp"
# Authentic, and no repetition would change them. They cover results of
# verification codes and ordinary replies from customers
_SETTLED = {"not_found", "unsupported_inbound_message"}
_Apply = Callable[[sqlite3.Connection, str, str], Row]


def verify_token(settings: Settings) -> str:
    """Derive the value Meta repeats when the callback address is registered."""
    return hmac.digest(
        settings.secret.get_secret_value().encode(), b"whatsapp-callback", "sha256"
    ).hex()


def create_app(settings: Settings) -> FastAPI:
    """Create only provider routes, without staff, customer or NVR handlers."""
    origin = settings.callback_origin
    sms, whatsapp = settings.sms, settings.whatsapp
    if not origin or not settings.sales or not settings.customers:
        raise ValueError("Callbacks disabled")
    if sms is None and whatsapp is None:
        raise ValueError("Configure SMS or WhatsApp")
    if sms and sms.status_callback_url not in (None, origin + SMS_STATUS):
        raise ValueError("The SMS status address must use the callback origin")
    service = Service(settings)
    app = FastAPI(
        title="Provider callbacks",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )

    @app.exception_handler(Refusal)
    async def refusal(request: Request, exc: Refusal) -> JSONResponse:
        """Return only application-level failure codes."""
        return error_response(exc.status, exc.code)

    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        """Ask the provider to try again when storage fails."""
        return error_response(503, "unavailable")

    for error in (sqlite3.Error, DatabaseBusy, InvalidDatabase, OSError):
        app.add_exception_handler(error, unavailable)

    def everywhere(apply: _Apply) -> None:
        """Apply one signed event to every organization that shares the sender."""
        with service.store(write=True) as store:
            installation = reward_notices.read_installation_id(store.conn)
            if installation is None:
                return
            for row in store.conn.execute("SELECT id FROM organizations").fetchall():
                try:
                    apply(store.conn, str(row["id"]), installation)
                except Refusal as exc:
                    if exc.code not in _SETTLED:
                        raise

    async def sms_event(request: Request, handler: Callable[..., Row]) -> Response:
        if sms is None:
            raise Refusal(404, "not_found")
        body = await read_bounded_body(request, MAX_CALLBACK_BYTES)
        stamp = reward_notices.now()
        fields: dict[str, object]
        if sms.provider == "twilio_v2010":
            try:
                form = dict(
                    parse_qsl(
                        body.decode("utf-8"),
                        keep_blank_values=True,
                        max_num_fields=100,
                    )
                )
            except ValueError:
                raise Refusal(422, "invalid_callback") from None
            signature = request.headers.get("x-twilio-signature", "")
            # The signed address comes from the configuration, never from Host
            fields = {"url": f"{origin}{request.url.path}", "form_params": form}
            sent = stamp
        else:
            signature = request.headers.get("x-sms-signature", "")
            raw = request.headers.get("x-sms-timestamp", "")
            if not (raw.isascii() and raw.isdigit() and len(raw) <= 12):
                raise Refusal(403, "invalid_signature")
            sent = int(raw)
            fields = {"raw_body": body}
        if not signature.isascii():
            raise Refusal(403, "invalid_signature")

        def apply(conn: sqlite3.Connection, org: str, installation: str) -> Row:
            return handler(
                conn,
                settings,
                organization_id=org,
                installation_id=installation,
                signature=signature,
                callback_ts=sent,
                now_ts=stamp,
                **fields,
            )

        await run_in_threadpool(everywhere, apply)
        return Response(status_code=204)

    @app.post(SMS_STATUS)
    async def sms_status(request: Request) -> Response:
        """Record whether an SMS arrived."""
        return await sms_event(
            request, reward_sms.apply_verified_sms_status_callback_in_tx
        )

    @app.post(SMS_MESSAGES)
    async def sms_message(request: Request) -> Response:
        """Honor a customer's STOP or START."""
        return await sms_event(request, reward_sms.apply_verified_sms_opt_out_in_tx)

    @app.get(WHATSAPP)
    async def whatsapp_handshake(request: Request) -> Response:
        """Prove to Meta that this address belongs to the installation."""
        query = request.query_params
        given = query.get("hub.verify_token", "").encode()
        challenge = query.get("hub.challenge", "")
        if (
            whatsapp is None
            or query.get("hub.mode") != "subscribe"
            or not hmac.compare_digest(given, verify_token(settings).encode())
            or not (challenge.isascii() and challenge.isalnum())
            or len(challenge) > 128
        ):
            raise Refusal(403, "forbidden")
        return PlainTextResponse(challenge, headers={"Cache-Control": "no-store"})

    @app.post(WHATSAPP)
    async def whatsapp_event(request: Request) -> Response:
        """Record WhatsApp results and opt-outs."""
        if whatsapp is None:
            raise Refusal(404, "not_found")
        body = await read_bounded_body(request, MAX_CALLBACK_BYTES)
        signature = request.headers.get("x-hub-signature-256", "")

        def apply(conn: sqlite3.Connection, org: str, installation: str) -> Row:
            return reward_whatsapp.apply_verified_whatsapp_webhook_in_tx(
                conn,
                settings,
                organization_id=org,
                installation_id=installation,
                raw_body=body,
                signature_header=signature,
            )

        await run_in_threadpool(everywhere, apply)
        return Response(status_code=204)

    return app


def main() -> None:
    """Start one loopback-only worker behind an independent HTTPS gateway."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("settings", type=Path)
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument(
        "--show-verify-token",
        action="store_true",
        help="print the value to register with Meta and exit",
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    if os.name == "posix":
        os.umask(0o077)
    try:
        settings = Settings.model_validate_json(args.settings.read_bytes())
        if args.show_verify_token:
            print(verify_token(settings))
            return
        app = create_app(settings)
    except (OSError, ValidationError, ValueError):
        parser.error("Invalid or disabled callback configuration")
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=args.port,
        proxy_headers=False,
        server_header=False,
        access_log=False,
        backlog=32,
        limit_concurrency=16,
        timeout_keep_alive=5,
        timeout_graceful_shutdown=10,
    )


if __name__ == "__main__":
    main()
