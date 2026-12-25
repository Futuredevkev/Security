"""Serve the customer-only application on its own private HTTPS hostname."""

import argparse
import os
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Annotated

import uvicorn
from fastapi import FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from . import private_photo, reward_email, reward_sms, reward_whatsapp
from .contact_preferences import (
    MultiChannelVerificationSender,
    VerificationSender,
    VerifyChannel,
)
from .db import DatabaseBusy, InvalidDatabase
from .models import Settings
from .portal_auth import Auth, Login, Register
from .portal_service import Command, Proof, execute
from .service import Refusal, Session
from .store import Row
from .throttle import DEVICE_SECONDS

_COOKIE = "__Host-customer"
_DEVICE = "__Host-customer-device"
_DIST = Path(__file__).parent / "web" / "portal" / "dist"
_PUBLIC_SW = Path(__file__).parent / "web" / "portal" / "public" / "sw.js"


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse(
        {"detail": code}, status_code=status, headers={"Cache-Control": "no-store"}
    )


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    """Read a binary upload stream without exceeding max_bytes in memory."""
    chunks = bytearray()
    async for chunk in request.stream():
        if len(chunks) + len(chunk) > max_bytes:
            raise Refusal(413, "invalid_input")
        chunks.extend(chunk)
    return bytes(chunks)


def _build_verification_sender(settings: Settings) -> VerificationSender | None:
    """Compose configured external OTP senders without enabling unconfigured channels."""
    senders: dict[VerifyChannel, VerificationSender] = {}
    email_sender = reward_email.email_verification_sender_from_settings(settings)
    if email_sender is not None:
        senders["email"] = email_sender
    sms_sender = reward_sms.sms_verification_sender_from_settings(settings)
    if sms_sender is not None:
        senders["sms"] = sms_sender
    whatsapp_sender = reward_whatsapp.whatsapp_verification_sender_from_settings(
        settings
    )
    if whatsapp_sender is not None:
        senders["whatsapp"] = whatsapp_sender
    if not senders:
        return None
    return MultiChannelVerificationSender(senders)


def create_app(
    settings: Settings,
    *,
    verification_sender: VerificationSender | None = None,
) -> FastAPI:
    """Create only customer routes, without staff, telemetry or NVR handlers."""
    origin = settings.portal_origin
    if not origin or not settings.sales or not settings.customers:
        raise ValueError("Portal disabled")
    auth = Auth(settings)
    effective_sender: VerificationSender | None = (
        verification_sender
        if verification_sender is not None
        else _build_verification_sender(settings)
    )
    app = FastAPI(
        title="Customer portal",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )

    @app.middleware("http")
    async def guard(request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Enforce a fixed origin, private responses and bounded JSON writes."""
        headers = request.headers
        if headers.get("host") != origin.removeprefix("https://"):
            return _error(400, "invalid_origin")
        if request.method not in {"GET", "HEAD"}:
            if headers.get("origin") != origin:
                return _error(403, "invalid_origin")
            content_type = headers.get("content-type", "").split(";")[0].strip().lower()
            length = headers.get("content-length", "")
            is_photo_upload = (
                request.method == "PUT" and request.url.path == "/api/v1/account/photo"
            )
            if is_photo_upload:
                if content_type not in private_photo.ALLOWED_INPUT_CONTENT_TYPES:
                    return _error(415, "invalid_input")
                if (
                    not re.fullmatch(r"[0-9]{1,7}", length)
                    or int(length) > private_photo.MAX_UPLOAD_BYTES
                    or "transfer-encoding" in headers
                ):
                    return _error(413, "invalid_input")
            else:
                if content_type != "application/json":
                    return _error(415, "invalid_input")
                if (
                    not re.fullmatch("[0-9]{1,5}", length)
                    or int(length) > 4096
                    or "transfer-encoding" in headers
                ):
                    return _error(413, "invalid_input")
            try:
                free = (
                    await run_in_threadpool(shutil.disk_usage, settings.database.parent)
                ).free
            except OSError:
                free = 0
            photo_ok = True
            if is_photo_upload and settings.private_photos_dir is not None:
                photo_ok = await run_in_threadpool(
                    private_photo.storage_space_available, settings
                )
            if (
                free < settings.min_free_mb * 1024 * 1024 or not photo_ok
            ) and request.url.path != "/api/v1/logout":
                return _error(503, "unavailable")
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; form-action 'self'",
                "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            }
        )
        return response

    @app.exception_handler(Refusal)
    async def refusal(request: Request, exc: Refusal) -> JSONResponse:
        """Return only application-level failure codes."""
        return _error(exc.status, exc.code)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        """Never reflect submitted passwords or identifiers."""
        return _error(422, "invalid_input")

    @app.exception_handler(sqlite3.IntegrityError)
    async def conflict(request: Request, exc: sqlite3.IntegrityError) -> JSONResponse:
        """Suppress internal constraint and table names."""
        return _error(409, "conflict")

    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        """Fail closed on storage errors."""
        return _error(503, "unavailable")

    for error in (sqlite3.Error, DatabaseBusy, InvalidDatabase, OSError):
        app.add_exception_handler(error, unavailable)

    def start(body: Login, request: Request, response: Response) -> Row:
        token, identity, device = auth.authenticate(
            body, request.cookies.get(_DEVICE, "")
        )
        response.set_cookie(
            _COOKIE,
            token,
            secure=True,
            httponly=True,
            samesite="strict",
            max_age=auth.ttl,
        )
        response.set_cookie(
            _DEVICE,
            device,
            secure=True,
            httponly=True,
            samesite="strict",
            max_age=DEVICE_SECONDS,
        )
        return identity

    @app.post("/api/v1/login")
    def login(body: Login, request: Request, response: Response) -> Row:
        """Issue a customer-only session."""
        return start(body, request, response)

    @app.post("/api/v1/register")
    def register(body: Register, request: Request, response: Response) -> Row:
        """Exchange one invitation or in-person recovery proof."""
        return start(body, request, response)

    @app.get("/api/v1/session")
    def session(request: Request) -> Row:
        """Resume a current browser session without exposing personal data."""
        token = request.cookies.get(_COOKIE, "")
        with auth.db.transaction() as conn:
            auth.subject(conn, Session(token), write=False)
        return dict(csrf=auth.csrf(token))

    @app.post("/api/v1/logout")
    def logout(request: Request, response: Response) -> Row:
        """Permit signed logout even under low free space."""
        return account(Proof(action="logout"), request, response)

    @app.post("/api/v1/account")
    def account(body: Command, request: Request, response: Response) -> Row:
        """Operate exclusively on the customer proven by the session."""
        session = Session(
            request.cookies.get(_COOKIE, ""), request.headers.get("X-CSRF-Token", "")
        )
        result = execute(auth, session, body, verification_sender=effective_sender)
        if body.action in ("close", "logout"):
            response.delete_cookie(
                _COOKIE, secure=True, httponly=True, samesite="strict"
            )
        return result

    @app.put("/api/v1/account/photo")
    async def upload_photo(
        request: Request,
        upload_token: Annotated[str, Header(alias="X-Photo-Upload-Token")],
    ) -> Row:
        """Upload or replace the signed-in titular's own voluntary photo."""
        session = Session(
            request.cookies.get(_COOKIE, ""), request.headers.get("X-CSRF-Token", "")
        )
        content_type = (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
        )
        raw_bytes = await _read_bounded_body(request, private_photo.MAX_UPLOAD_BYTES)
        return await run_in_threadpool(
            private_photo.upload_portal,
            auth,
            session,
            upload_token=upload_token,
            content_type=content_type,
            raw_bytes=raw_bytes,
        )

    @app.get("/api/v1/account/photo/{photo_id}")
    def read_photo(photo_id: str, request: Request) -> Response:
        """Serve the signed-in titular's own decrypted thumbnail with no-store."""
        session = Session(request.cookies.get(_COOKIE, ""))
        raw, content_type = private_photo.read_portal(auth, session, photo_id)
        return Response(
            content=raw,
            media_type=content_type,
            headers={
                "Pragma": "no-cache",
                "Content-Disposition": "inline",
                "Cross-Origin-Resource-Policy": "same-origin",
            },
        )

    @app.get("/sw.js")
    def service_worker() -> Response:
        """Serve the portal-only Web Push Service Worker under strict portal headers."""
        built = _DIST / "sw.js"
        source = built if built.is_file() else _PUBLIC_SW
        if not source.is_file():
            return _error(404, "not_found")
        return Response(
            content=source.read_bytes(),
            media_type="text/javascript; charset=utf-8",
            headers={"Service-Worker-Allowed": "/"},
        )

    if (_DIST / "index.html").is_file():
        app.mount("/", StaticFiles(directory=_DIST, html=True))
    return app


def main() -> None:
    """Start one loopback-only worker behind an independent HTTPS gateway."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("settings", type=Path)
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    if not (_DIST / "index.html").is_file():
        parser.error("Build the customer portal before starting")
    if os.name == "posix":
        os.umask(0o077)
    try:
        settings = Settings.model_validate_json(args.settings.read_bytes())
        app = create_app(settings)
    except (OSError, ValidationError, ValueError):
        parser.error("Invalid or disabled customer configuration")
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
