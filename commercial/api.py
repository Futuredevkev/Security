"""FastAPI transport for the local commercial administration application."""

import logging
import re
import sqlite3
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from . import (
    assistance,
    campaigns,
    customers,
    import_inputs,
    imports,
    incentives,
    orders,
    private_photo,
    private_profile,
    readiness,
    reward_email,
    reward_notices,
    reward_push,
    reward_sms,
    reward_whatsapp,
    sales,
    sales_inputs,
    staff_chat,
    staff_notices,
    team,
)
from .contact_preferences import ExternalChannel
from .customer_inputs import Read, Write
from .db import DatabaseBusy, InvalidDatabase
from .insights import modules
from .insights.access import Access
from .insights.export import Exports
from .insights.occupancy import Anchor
from .insights.report import Window
from .insights.views import report
from .models import (
    Branch,
    Business,
    Collection,
    Device,
    EditUser,
    Identifier,
    Integration,
    Login,
    NewUser,
    OrganizationUpdate,
    Rename,
    Resource,
    Settings,
    Setup,
)
from .requests import error_response, read_bounded_body
from .reward_dispatcher import RewardDispatcher
from .reward_notices import NoticeTransport
from .runtime import Runtime
from .sales_verification import Verification
from .service import Refusal, Service, Session
from .store import Row
from .throttle import DEVICE_SECONDS

if TYPE_CHECKING:
    from local_ai import Planner


logger = logging.getLogger(__name__)
_COOKIE = "__Host-commercial"
_DEVICE = "__Host-commercial-device"
_Key = Annotated[UUID, Header(alias="Idempotency-Key")]


def _session(request: Request) -> Session:
    return Session(
        request.cookies.get(_COOKIE, ""), request.headers.get("X-CSRF-Token", "")
    )


_Auth = Annotated[Session, Depends(_session)]


def create_app(
    settings: Settings,
    *,
    staff_planner: "Planner | None" = None,
    reward_transports: Mapping[ExternalChannel, NoticeTransport] | None = None,
) -> FastAPI:
    """Construct the commercial application without importing Frigate."""
    service = Service(settings)
    runtime = Runtime(service)
    resolved_transports: dict[ExternalChannel, NoticeTransport] = {}
    email_transport = reward_email.email_transport_from_settings(settings)
    if email_transport is not None:
        resolved_transports["email"] = email_transport
    sms_transport = reward_sms.sms_transport_from_settings(settings)
    if sms_transport is not None:
        resolved_transports["sms"] = sms_transport
    whatsapp_transport = reward_whatsapp.whatsapp_transport_from_settings(settings)
    if whatsapp_transport is not None:
        resolved_transports["whatsapp"] = whatsapp_transport
    push_transport = reward_push.push_transport_from_settings(settings)
    if push_transport is not None:
        resolved_transports["push"] = push_transport
    if reward_transports is not None:
        resolved_transports.update(reward_transports)
    active_transports: Mapping[ExternalChannel, NoticeTransport] | None = (
        resolved_transports or None
    )
    dispatcher = RewardDispatcher(runtime, transports=active_transports)
    notifier = staff_notices.Notifier(service, runtime.space_available)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(service.db.migrate)
        await run_in_threadpool(assistance.clear_disabled, service)
        wal = await run_in_threadpool(service.db.open_wal)
        try:
            await run_in_threadpool(runtime.reconcile)
            checks = Verification(runtime)
            checks.start()
            dispatcher.start()
            notifier.start()
            logger.info("Commercial administration ready")
            try:
                yield
            finally:
                await run_in_threadpool(notifier.stop)
                await run_in_threadpool(dispatcher.stop)
                await run_in_threadpool(checks.stop)
                await run_in_threadpool(runtime.stop)
                logger.info("Commercial administration stopped")
        finally:
            await run_in_threadpool(wal.close)

    app = FastAPI(
        title="Commercial administration",
        version="1.0.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )
    api = APIRouter(prefix="/api/v1")

    @app.middleware("http")
    async def guard(request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Require same-origin writes and a bounded JSON body before parsing."""
        if request.headers.get("host") != settings.origin.removeprefix("https://"):
            return error_response(400, "invalid_origin")
        if request.method not in {"GET", "HEAD"}:
            if request.headers.get("origin") != settings.origin:
                return error_response(403, "invalid_origin")
            content_type = (
                request.headers.get("content-type", "").split(";")[0].strip().lower()
            )
            length = request.headers.get("content-length", "")
            is_photo_upload = (
                request.method == "PUT"
                and request.url.path == "/api/v1/customers/private/photo"
            )
            if is_photo_upload:
                if content_type not in private_photo.ALLOWED_INPUT_CONTENT_TYPES:
                    return error_response(415, "invalid_input")
                if (
                    not re.fullmatch(r"[0-9]{1,7}", length)
                    or int(length) > private_photo.MAX_UPLOAD_BYTES
                    or "transfer-encoding" in request.headers
                ):
                    return error_response(413, "invalid_input")
            else:
                if content_type != "application/json":
                    return error_response(415, "invalid_input")
                if (
                    not re.fullmatch(r"[0-9]{1,5}", length)
                    or int(length) > 8192
                    or "transfer-encoding" in request.headers
                ):
                    return error_response(413, "invalid_input")
            if request.url.path not in {"/api/v1/logout", "/api/v1/integration"}:
                try:
                    available = await run_in_threadpool(runtime.space_available)
                    if (
                        available
                        and is_photo_upload
                        and settings.private_photos_dir is not None
                    ):
                        available = await run_in_threadpool(
                            private_photo.storage_space_available, settings
                        )
                except OSError:
                    available = False
                if not available:
                    return error_response(503, "unavailable")
        started = time.monotonic()
        response = await call_next(request)
        if request.url.path.startswith("/api/v1/"):
            # Only the route template may be logged. Never log URLs or inputs.
            route = getattr(request.scope.get("route"), "path", "unknown")
            elapsed = (time.monotonic() - started) * 1000
            logger.info(
                "Commercial route=%s status=%s elapsed_ms=%.2f",
                route,
                response.status_code,
                elapsed,
            )
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:",
            }
        )
        return response

    @app.exception_handler(Refusal)
    async def refusal(request: Request, exc: Refusal) -> JSONResponse:
        """Return safe application codes."""
        return error_response(exc.status, exc.code)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        """Never echo sensitive validation input."""
        return error_response(422, "invalid_input")

    @app.exception_handler(sqlite3.IntegrityError)
    async def conflict(request: Request, exc: sqlite3.IntegrityError) -> JSONResponse:
        """Do not disclose foreign identifiers or constraint names."""
        return error_response(409, "conflict")

    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        """Record only a bounded failure category."""
        logger.error("Commercial storage unavailable (%s)", type(exc).__name__)
        return error_response(503, "unavailable")

    for error in (sqlite3.Error, DatabaseBusy, InvalidDatabase, OSError):
        app.add_exception_handler(error, unavailable)

    @api.get("/status")
    def status() -> Row:
        """Report whether the first owner is missing."""
        with service.store() as store:
            return {"setup_required": store.empty()}

    def issue(body: Setup | Login, request: Request, response: Response) -> Row:
        token, identity, device = service.authenticate(
            body, request.cookies.get(_DEVICE, "")
        )
        response.set_cookie(
            _COOKIE,
            token,
            secure=True,
            httponly=True,
            samesite="strict",
            max_age=settings.session_seconds,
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

    @api.post("/setup")
    def setup(body: Setup, request: Request, response: Response) -> Row:
        """Enroll the first owner with a private installation token."""
        return issue(body, request, response)

    @api.post("/login")
    def login(body: Login, request: Request, response: Response) -> Row:
        """Open an organization-scoped staff session."""
        return issue(body, request, response)

    @api.post("/logout", status_code=204)
    def logout(session: _Auth) -> Response:
        """End the current session."""
        service.logout(session)
        response = Response(status_code=204)
        response.delete_cookie(_COOKIE, secure=True, httponly=True, samesite="strict")
        return response

    @api.get("/me")
    def me(session: _Auth) -> Row:
        """Return the signed-in staff context."""
        return service.me(session)

    @api.get("/health")
    def health(session: _Auth) -> Row:
        """Summarize local storage readiness and observer health."""
        return runtime.health(session)

    @api.post("/integration")
    def integration(body: Integration, session: _Auth, key: _Key) -> Row:
        """Enable or stop the locally provisioned event source."""
        if body.enabled and not runtime.space_available():
            raise Refusal(503, "unavailable")
        service.command(session, str(key), "integration", body)
        runtime.reconcile()
        return runtime.health(session)

    @api.patch("/organization")
    def organization(body: OrganizationUpdate, session: _Auth, key: _Key) -> Row:
        """Update the owner's organization defaults."""
        return service.command(session, str(key), "organizations", body)

    @api.post("/customers/read")
    def read_customer(body: Read, session: _Auth) -> Row:
        """Read scoped customer data without credentials or names in URLs."""
        return customers.execute(service, session, body)

    @api.post("/customers/write")
    def change_customer(body: Write, session: _Auth, key: _Key) -> Row:
        """Perform one voluntary customer operation."""
        return customers.execute(service, session, body, str(key))

    @api.post("/customers/private/read")
    def read_private_customer(body: private_profile.StaffRead, session: _Auth) -> Row:
        """Read or export encrypted private customer profile as an authorized owner."""
        return private_profile.execute_staff(service, session, body)

    @api.post("/customers/private/write")
    def write_private_customer(
        body: private_profile.StaffWrite, session: _Auth, key: _Key
    ) -> Row:
        """Perform one audited owner mutation on an encrypted private profile."""
        return private_profile.execute_staff(service, session, body, str(key))

    @api.post("/customers/private/photo/prepare")
    def prepare_private_photo(
        body: private_photo.StaffPhotoPrepare, session: _Auth
    ) -> Row:
        """Issue a short-lived upload token for an authorized owner photo upload."""
        return private_photo.prepare_staff(service, session, body)

    @api.put("/customers/private/photo")
    async def upload_private_photo(
        request: Request,
        session: _Auth,
        key: _Key,
        upload_token: Annotated[str, Header(alias="X-Photo-Upload-Token")],
    ) -> Row:
        """Validate, sanitize, encrypt, and store one voluntary customer photo."""
        content_type = (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
        )
        raw_bytes = await read_bounded_body(request, private_photo.MAX_UPLOAD_BYTES)
        return await run_in_threadpool(
            private_photo.upload_staff,
            service,
            session,
            upload_token=upload_token,
            content_type=content_type,
            raw_bytes=raw_bytes,
            key=str(key),
        )

    @api.get("/customers/private/photo/{photo_id}")
    def read_private_photo(
        photo_id: str,
        session: _Auth,
        purpose: Annotated[private_photo.ReadPurpose, Query()] = "award_contact",
    ) -> Response:
        """Serve one decrypted private customer thumbnail exclusively to an owner."""
        raw, content_type = private_photo.read_staff(
            service, session, photo_id, purpose=purpose
        )
        return Response(
            content=raw,
            media_type=content_type,
            headers={
                "Pragma": "no-cache",
                "Content-Disposition": "inline",
                "Cross-Origin-Resource-Policy": "same-origin",
            },
        )

    @api.post("/sales/analysis")
    def change_analysis(body: modules.Change, session: _Auth, key: _Key) -> Row:
        """Pause or resume an installed branch projection as its owner."""
        return modules.change(service, session, body, str(key))

    @api.post("/sales/ask")
    async def ask(request: Request, body: staff_chat.Question, session: _Auth) -> Row:
        """Run a bounded staff read with the current session."""
        return await staff_chat.ask(request, service, session, body, staff_planner)

    @api.post("/sales/campaigns")
    def customer_campaigns(body: campaigns.Command, session: _Auth, key: _Key) -> Row:
        """Manage branch campaigns and review customer awards."""
        return campaigns.execute(service, session, body, str(key))

    @api.post("/rewards/notices/read")
    def read_reward_notices(
        body: reward_notices.StaffNoticeRead, session: _Auth
    ) -> Row:
        """Read owner-only reward notice queue, policy, detail, or aggregate metrics."""
        return reward_notices.execute_staff_read(
            service,
            session,
            body,
            worker_running=dispatcher.running,
            transports=active_transports,
        )

    @api.post("/rewards/notices/write")
    def write_reward_notices(
        body: reward_notices.StaffNoticeWrite, session: _Auth, key: _Key
    ) -> Row:
        """Perform one audited owner mutation on reward notices or dispatch policy."""
        return reward_notices.execute_staff_write(
            service,
            session,
            body,
            str(key),
            worker_running=dispatcher.running,
            transports=active_transports,
        )

    @api.post("/sales/orders")
    def mobile_orders(body: orders.Command, session: _Auth, key: _Key) -> Row:
        """Review orders or perform one authorized transition."""
        return orders.execute(service, session, body, str(key))

    @api.post("/staff/notices")
    def read_staff_notices(body: staff_notices.Command, session: _Auth) -> Row:
        """List or acknowledge the notices addressed to this worker."""
        return staff_notices.execute(service, session, body)

    @api.post("/readiness")
    def read_readiness(body: readiness.Command, session: _Auth) -> Row:
        """Show what each feature needs before real use, or record a review."""
        return readiness.execute(service, session, body)

    @api.post("/sales/import")
    def pos_import(body: import_inputs.Command, session: _Auth) -> Row:
        """Review or advance a local simulated delivery."""
        return imports.execute(service, session, body)

    @api.post("/sales/read")
    def sales_read(body: sales_inputs.Read, session: _Auth) -> Row:
        """Read one scoped counter, report or program view."""
        return sales.read(service, session, body)

    @api.post("/sales/write")
    def sales_write(body: sales_inputs.Write, session: _Auth, key: _Key) -> Row:
        """Atomically confirm one economic command."""
        return sales.write(service, session, body, str(key))

    @api.post("/assistance")
    def simulate(body: assistance.Command, session: _Auth, key: _Key) -> Row:
        """Run one voluntary synthetic exercise without issuing a credential."""
        return assistance.execute(service, session, body, str(key))

    @api.post("/team/incentives")
    def rehearsal(body: incentives.Command, session: _Auth, key: _Key) -> Row:
        """Read private projections or advance a synthetic team period."""
        return incentives.execute(service, session, body, str(key))

    @api.post("/team/read")
    def team_read(body: team.View, session: _Auth) -> Row:
        """Show scoped synthetic assignments."""
        return team.execute(service, session, body)

    @api.post("/team/write")
    def team_write(body: team.Command, session: _Auth, key: _Key) -> Row:
        """Record one synthetic assignment event."""
        return team.execute(service, session, body, str(key))

    exports = Exports()

    @api.post("/insights/export")
    def download(session: _Auth, window: Annotated[Window, Query()]) -> Response:
        """Download one bounded aggregate report."""
        return Response(
            exports.build(runtime, session, window),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="insights.csv"'},
        )

    @api.post("/insights/access")
    def configure_access(body: Access, session: _Auth, key: _Key) -> Row:
        """Create or supersede an authorized access mapping."""
        return service.command(session, str(key), "access", body)

    @api.post("/insights/anchor")
    def anchor(body: Anchor, session: _Auth, key: _Key) -> Row:
        """Verify or correct an installation count."""
        return service.command(
            session, str(key), "anchor", body, covered=runtime.covered
        )

    @api.get("/insights")
    def dashboard(session: _Auth, window: Annotated[Window, Query()]) -> Row:
        """Read observed traffic and incomplete evidence."""
        return report(runtime, session, window)

    @api.get("/{collection}")
    def page(
        collection: Collection,
        session: _Auth,
        cursor: Annotated[str | None, Query(max_length=32)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> Row:
        """List the next bounded page of authorized records."""
        position: str | int
        if collection == "audit":
            if cursor is not None and (
                not re.fullmatch("[0-9]{1,19}", cursor) or int(cursor) >= 2**63
            ):
                raise Refusal(422, "invalid_input")
            position = int(cursor) if cursor else 2**63 - 1
        else:
            if cursor is not None and not re.fullmatch("[0-9a-f]{32}", cursor):
                raise Refusal(422, "invalid_input")
            position = cursor or ""
        return service.page(session, collection, position, limit)

    @api.post("/{resource}")
    def create(
        resource: Resource,
        body: Business | Branch | Device | NewUser,
        session: _Auth,
        key: _Key,
    ) -> Row:
        """Create a resource within the current organization."""
        expected = {
            "businesses": Business,
            "branches": Branch,
            "installations": Device,
            "registers": Device,
            "users": NewUser,
        }
        if type(body) is not expected[resource]:
            raise Refusal(422, "invalid_input")
        return service.command(session, str(key), resource, body)

    @api.patch("/{resource}/{target}")
    def update(
        resource: Resource,
        target: Identifier,
        body: Rename | EditUser,
        session: _Auth,
        key: _Key,
    ) -> Row:
        """Update one resource at an expected version."""
        if (resource == "users") != isinstance(body, EditUser):
            raise Refusal(422, "invalid_input")
        return service.command(session, str(key), resource, body, target)

    app.include_router(api)
    dist = Path(__file__).parent / "web" / "dist"
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True))
    return app
