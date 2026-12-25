"""End-to-end security, sanitization, encryption, and lifecycle tests for private photos."""

import io
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from commercial import private_photo
from commercial.db import Database
from commercial.models import Settings
from commercial.portal import create_app as create_portal_app
from commercial.private_crypto import init_keyring_file, photo_blob_path
from commercial.service import Refusal
from commercial.store import Row, Store
from commercial.tests.test_api import ORIGIN, PASSWORD, ROOT
from commercial.tests.test_portal import PORTAL, PortalFixture

PRIVATE_ROOT = ROOT + "customers/private/"
EXIF_CAMERA_SENTINEL = "SentinelCameraModel991"
EXIF_DESC_SENTINEL = "SentinelPrivateNote884"


def _make_jpeg_with_exif_gps(width: int = 640, height: int = 320) -> bytes:
    """Build a synthetic landscape JPEG with distinct corners, EXIF rotation 6, and GPS."""
    img = Image.new("RGB", (width, height), (20, 120, 200))
    # Paint top-left quadrant red and bottom-right quadrant yellow to verify rotation.
    for x in range(width // 2):
        for y in range(height // 2):
            img.putpixel((x, y), (220, 20, 20))
    for x in range(width // 2, width):
        for y in range(height // 2, height):
            img.putpixel((x, y), (240, 220, 20))

    exif = img.getexif()
    exif[0x0112] = (
        6  # Rotate 90 degrees CW (landscape 640x320 becomes portrait 320x640)
    )
    exif[0x010F] = EXIF_CAMERA_SENTINEL
    exif[0x010E] = EXIF_DESC_SENTINEL
    # Populate GPS IFD (tag 0x8825) with synthetic Montevideo-like coordinates.
    gps_ifd = exif.get_ifd(0x8825)
    gps_ifd[1] = "S"
    gps_ifd[2] = (34.0, 54.0, 0.0)
    gps_ifd[3] = "W"
    gps_ifd[4] = (56.0, 10.0, 0.0)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90, exif=exif.tobytes())
    return buf.getvalue()


def _make_rgba_png(
    width: int = 240,
    height: int = 240,
    color: tuple[int, int, int, int] = (40, 180, 90, 160),
) -> bytes:
    img = Image.new("RGBA", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_webp(
    width: int = 200,
    height: int = 200,
    color: tuple[int, int, int] = (140, 60, 190),
    *,
    animated: bool = False,
) -> bytes:
    img1 = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    if animated:
        img2 = Image.new("RGB", (width, height), (20, 200, 120))
        img1.save(buf, format="WEBP", save_all=True, append_images=[img2], duration=100)
    else:
        img1.save(buf, format="WEBP", quality=85)
    return buf.getvalue()


class PrivatePhotoTest(PortalFixture):
    """Verify voluntary photo validation, EXIF removal, encryption, access, and cleanup."""

    def setUp(self) -> None:
        super().setUp()
        self.key_file = Path(self.directory) / "private-keyring.json"
        self.photos_dir = Path(self.directory) / "private-photos"
        init_keyring_file(self.key_file, "k1")
        self.photo_config = self.config.model_copy(
            update=dict(
                private_profiles=True,
                private_keyring_file=self.key_file,
                private_photos_dir=self.photos_dir,
            )
        )
        self.owner_photo = self.login(settings=self.photo_config)

    def _enroll_portal(
        self,
        number: str,
        alias: str,
        *,
        settings: Settings | None = None,
        join_loyalty: bool = False,
    ) -> tuple[TestClient, str]:
        invite = self.staff_action("invite")["code"]
        cfg = settings or self.photo_config
        client = self.enterContext(
            TestClient(
                create_portal_app(cfg),
                base_url=PORTAL,
                headers={"Origin": PORTAL},
            )
        )
        reg = client.post(
            ROOT + "register",
            json=dict(
                number=number,
                password=PASSWORD,
                code=invite,
                consent=True,
                profile=dict(name=alias, language="es-UY"),
                visits=False,
            ),
        )
        self.assertEqual(reg.status_code, 200, reg.text)
        client.headers["X-CSRF-Token"] = reg.json()["csrf"]
        if join_loyalty:
            joined = client.post(
                ROOT + "account",
                json=dict(action="join", version=1, confirmed=True, segmentation=True),
            )
            self.assertEqual(joined.status_code, 200, joined.text)
        with self.db.transaction() as conn:
            customer_id = str(
                conn.execute(
                    "SELECT customer_id FROM portal_account WHERE number=?", (number,)
                ).fetchone()[0]
            )
        return client, customer_id

    def _portal_cmd(
        self, client: TestClient, action: str, status: int = 200, **fields: Any
    ) -> Row:
        response = client.post(ROOT + "account", json={"action": action, **fields})
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        if status >= 400:
            self.assertEqual(set(response.json()), {"detail"})
        return dict(response.json())

    def _portal_upload(
        self,
        client: TestClient,
        data: bytes,
        *,
        content_type: str = "image/jpeg",
        version: int = 0,
        status: int = 200,
        token: str | None = None,
    ) -> Row:
        upload_token = token
        if upload_token is None:
            prep = self._portal_cmd(
                client,
                "private_photo_prepare",
                password=PASSWORD,
                version=version,
                confirmed=True,
            )
            upload_token = str(prep["upload_token"])
        response = client.put(
            ROOT + "account/photo",
            content=data,
            headers={
                "Content-Type": content_type,
                "X-Photo-Upload-Token": upload_token,
            },
        )
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        if status >= 400:
            self.assertEqual(set(response.json()), {"detail"})
        return dict(response.json())

    def _staff_private(
        self,
        action: str,
        customer_id: str,
        status: int = 200,
        *,
        client: TestClient | None = None,
        branch_id: str | None = None,
        key: str | None = None,
        **fields: Any,
    ) -> Row:
        read = action in {"summary", "reveal", "export", "history", "photo_history"}
        response = (client or self.owner_photo).post(
            PRIVATE_ROOT + ("read" if read else "write"),
            headers={} if read else {"Idempotency-Key": key or str(uuid4())},
            json={
                "action": action,
                "branch_id": branch_id or self.branch_id,
                "customer_id": customer_id,
                **fields,
            },
        )
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        if status >= 400:
            self.assertEqual(set(response.json()), {"detail"})
        return dict(response.json())

    def _staff_photo_prepare(
        self,
        customer_id: str,
        status: int = 200,
        *,
        client: TestClient | None = None,
        branch_id: str | None = None,
        version: int = 0,
        request_evidence: str = "in_person_verified",
        titular_verified_in_person: bool = True,
        photo_authorized: bool = True,
    ) -> Row:
        response = (client or self.owner_photo).post(
            PRIVATE_ROOT + "photo/prepare",
            json=dict(
                branch_id=branch_id or self.branch_id,
                customer_id=customer_id,
                version=version,
                request_evidence=request_evidence,
                titular_verified_in_person=titular_verified_in_person,
                photo_authorized=photo_authorized,
            ),
        )
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        if status >= 400:
            self.assertEqual(set(response.json()), {"detail"})
        return dict(response.json())

    def _staff_photo_upload(
        self,
        token: str,
        data: bytes,
        *,
        content_type: str = "image/jpeg",
        client: TestClient | None = None,
        key: str | None = None,
        status: int = 200,
    ) -> Row:
        response = (client or self.owner_photo).put(
            PRIVATE_ROOT + "photo",
            content=data,
            headers={
                "Content-Type": content_type,
                "X-Photo-Upload-Token": token,
                "Idempotency-Key": key or str(uuid4()),
            },
        )
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        if status >= 400:
            self.assertEqual(set(response.json()), {"detail"})
        return dict(response.json())

    def test_settings_and_guard_boundaries(self) -> None:
        """Private photo directory stays outside web roots and guard restricts binary uploads."""
        base = {
            "database": str(self.settings.database),
            "origin": ORIGIN,
            "secret": self.settings.secret.get_secret_value(),
            "customers": True,
            "private_profiles": True,
            "private_keyring_file": str(self.key_file),
        }
        web_dir = (Path(private_photo.__file__).resolve().parent / "web").resolve()
        for bad_dir in (
            Path("relative/photos"),
            self.settings.database,
            self.settings.database.parent,
            self.key_file,
            web_dir / "dist" / "photos",
            web_dir / "portal" / "dist" / "photos",
        ):
            with self.subTest(bad_dir=str(bad_dir)), self.assertRaises(ValidationError):
                Settings.model_validate({**base, "private_photos_dir": str(bad_dir)})

        # Default disabled settings advertise private_photos=False.
        self.assertFalse(self.staff.get(ROOT + "me").json()["private_photos"])
        self.assertTrue(self.owner_photo.get(ROOT + "me").json()["private_photos"])
        titular_off, _ = self._enroll_portal("10" * 8, "OffPhoto", settings=self.config)
        self.assertFalse(
            self._portal_cmd(titular_off, "view")["profile"]["private_photos"]
        )
        self._portal_cmd(
            titular_off,
            "private_photo_prepare",
            403,
            password=PASSWORD,
            version=0,
            confirmed=True,
        )

        # Unconfigured photo storage fails closed with 503 while text profiles still work.
        no_dir_cfg = self.photo_config.model_copy(update=dict(private_photos_dir=None))
        titular_nodir, _ = self._enroll_portal(
            "11" * 8, "NoDirPhoto", settings=no_dir_cfg
        )
        self.assertFalse(
            self._portal_cmd(titular_nodir, "view")["profile"]["private_photos"]
        )
        res_nodir = self._portal_cmd(
            titular_nodir,
            "private_photo_prepare",
            503,
            password=PASSWORD,
            version=0,
            confirmed=True,
        )
        self.assertEqual(res_nodir["detail"], "photo_storage_unconfigured")

        # Guard boundaries on portal and staff routes.
        titular, _ = self._enroll_portal("12" * 8, "GuardUser")
        prep = self._portal_cmd(
            titular,
            "private_photo_prepare",
            password=PASSWORD,
            version=0,
            confirmed=True,
        )
        token = str(prep["upload_token"])

        # JSON routes still reject image content types and oversized JSON bodies.
        self.assertEqual(
            titular.post(
                ROOT + "account",
                content=_make_rgba_png(),
                headers={"Content-Type": "image/png"},
            ).status_code,
            415,
        )
        self.assertEqual(
            self.owner_photo.post(
                PRIVATE_ROOT + "write",
                content=_make_rgba_png(),
                headers={
                    "Content-Type": "image/png",
                    "Idempotency-Key": str(uuid4()),
                },
            ).status_code,
            415,
        )
        # Photo PUT rejects wrong origin, wrong host, SVG/HTML/JSON content types, and > 2 MiB.
        self.assertEqual(
            titular.put(
                ROOT + "account/photo",
                content=_make_rgba_png(),
                headers={
                    "Origin": ORIGIN,
                    "Content-Type": "image/png",
                    "X-Photo-Upload-Token": token,
                },
            ).status_code,
            403,
        )
        for bad_mime in ("image/svg+xml", "text/html", "application/json", "image/gif"):
            self.assertEqual(
                titular.put(
                    ROOT + "account/photo",
                    content=b"<svg></svg>",
                    headers={
                        "Content-Type": bad_mime,
                        "X-Photo-Upload-Token": token,
                    },
                ).status_code,
                415,
            )
        # Arbitrary URL strings cannot be fetched or accepted.
        self.assertEqual(
            titular.put(
                ROOT + "account/photo",
                content=b"https://example.test/evil.jpg",
                headers={
                    "Content-Type": "image/jpeg",
                    "X-Photo-Upload-Token": token,
                },
            ).status_code,
            422,
        )
        # Oversized body (> 2 MiB) rejected at middleware boundary with 413.
        oversized = b"\xff\xd8\xff" + b"0" * (private_photo.MAX_UPLOAD_BYTES + 64)
        self.assertEqual(
            titular.put(
                ROOT + "account/photo",
                content=oversized,
                headers={
                    "Content-Type": "image/jpeg",
                    "X-Photo-Upload-Token": token,
                },
            ).status_code,
            413,
        )
        # Low disk space on photo mount fails closed with 503.
        with patch.object(private_photo, "storage_space_available", return_value=False):
            low_disk = titular.put(
                ROOT + "account/photo",
                content=_make_rgba_png(),
                headers={
                    "Content-Type": "image/png",
                    "X-Photo-Upload-Token": token,
                },
            )
            self.assertEqual(low_disk.status_code, 503)
            self.assertEqual(low_disk.json()["detail"], "unavailable")

    def test_image_sanitization_exif_gps_and_rejections(self) -> None:
        """Sanitize JPEG/PNG/WebP, transpose EXIF orientation, strip all EXIF/GPS, reject attacks."""
        titular, cust_id = self._enroll_portal("21" * 8, "ExifUser")
        jpeg_with_gps = _make_jpeg_with_exif_gps(640, 320)
        self.assertIn(EXIF_CAMERA_SENTINEL.encode("ascii"), jpeg_with_gps)
        self.assertIn(EXIF_DESC_SENTINEL.encode("ascii"), jpeg_with_gps)
        with Image.open(io.BytesIO(jpeg_with_gps)) as src_img:
            self.assertEqual(src_img.getexif().get(0x0112), 6)
            self.assertTrue(src_img.getexif().get_ifd(0x8825))

        # Reject invalid/malicious uploads without leaving files on disk.
        prep = self._portal_cmd(
            titular,
            "private_photo_prepare",
            password=PASSWORD,
            version=0,
            confirmed=True,
        )
        token = str(prep["upload_token"])
        tiny_png = _make_rgba_png(16, 16)
        extreme_aspect_png = _make_rgba_png(3200, 32)
        huge_dim_png = _make_rgba_png(4200, 4200)
        animated_webp = _make_webp(120, 120, animated=True)
        truncated_jpeg = jpeg_with_gps[:120]

        for label, payload, mime in (
            ("empty", b"", "image/jpeg"),
            ("corrupt", b"not-an-image-at-all", "image/jpeg"),
            ("truncated", truncated_jpeg, "image/jpeg"),
            (
                "svg_disguised",
                b"<svg xmlns='http://www.w3.org/2000/svg'/>",
                "image/jpeg",
            ),
            (
                "html_disguised",
                b"<!doctype html><script>alert(1)</script>",
                "image/png",
            ),
            ("mime_mismatch", _make_rgba_png(120, 120), "image/jpeg"),
            ("too_small", tiny_png, "image/png"),
            ("extreme_aspect", extreme_aspect_png, "image/png"),
            ("too_large_dim", huge_dim_png, "image/png"),
            ("animated_webp", animated_webp, "image/webp"),
        ):
            with self.subTest(case=label):
                err = self._portal_upload(
                    titular, payload, content_type=mime, status=422, token=token
                )
                self.assertEqual(err["detail"], "invalid_image")

        # Zero files written after all rejected uploads.
        self.assertFalse(self.photos_dir.exists() and any(self.photos_dir.rglob("*")))

        # Valid JPEG with EXIF rotation 6 and GPS succeeds using the prepared token.
        uploaded = self._portal_upload(
            titular, jpeg_with_gps, content_type="image/jpeg", token=token
        )
        photo_id = str(uploaded["photo_id"])
        self.assertEqual(uploaded["version"], 1)
        self.assertEqual(uploaded["content_type"], "image/webp")
        # Rotated 90 deg CW: 640x320 becomes portrait 160x320.
        self.assertEqual(uploaded["width"], 160)
        self.assertEqual(uploaded["height"], 320)

        # Encrypted file on disk is opaque ciphertext and contains no magic headers or EXIF.
        blob_file = photo_blob_path(self.photos_dir, photo_id)
        self.assertTrue(blob_file.is_file())
        cipher_bytes = blob_file.read_bytes()
        self.assertNotIn(b"RIFF", cipher_bytes[:16])
        self.assertNotIn(b"WEBP", cipher_bytes[:16])
        self.assertNotIn(b"\xff\xd8", cipher_bytes[:8])
        self.assertNotIn(EXIF_CAMERA_SENTINEL.encode("ascii"), cipher_bytes)
        self.assertNotIn(EXIF_DESC_SENTINEL.encode("ascii"), cipher_bytes)

        # Download decrypted thumbnail and confirm zero EXIF/GPS and correct pixel transpose.
        dl = titular.get(ROOT + f"account/photo/{photo_id}")
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl.headers["cache-control"], "no-store")
        self.assertEqual(dl.headers["pragma"], "no-cache")
        self.assertEqual(dl.headers["x-content-type-options"], "nosniff")
        self.assertEqual(dl.headers["cross-origin-resource-policy"], "same-origin")
        self.assertEqual(dl.headers["content-type"], "image/webp")
        self.assertNotIn(EXIF_CAMERA_SENTINEL.encode("ascii"), dl.content)
        self.assertNotIn(EXIF_DESC_SENTINEL.encode("ascii"), dl.content)
        self.assertNotIn(b"Exif", dl.content)

        with Image.open(io.BytesIO(dl.content)) as out_img:
            self.assertEqual(out_img.format, "WEBP")
            self.assertEqual(out_img.size, (160, 320))
            self.assertEqual(len(out_img.getexif()), 0)
            self.assertFalse(out_img.getexif().get_ifd(0x8825))
            self.assertNotIn("exif", out_img.info)
            self.assertNotIn("xmp", out_img.info)
            self.assertNotIn("icc_profile", out_img.info)
            # Top-left red quadrant rotated 90 deg CW should now sit in top-right quadrant.
            pixel = out_img.convert("RGB").getpixel((130, 30))
            assert isinstance(pixel, tuple)
            r, g, b = pixel
            self.assertGreater(r, 180)
            self.assertLess(g, 80)
            self.assertLess(b, 80)

        # Single-use upload token cannot be reused.
        self._portal_upload(
            titular, _make_rgba_png(), content_type="image/png", status=403, token=token
        )

        # Replace with RGBA PNG and then WebP cleanly rotates photo_id and deletes old blob.
        replaced_png = self._portal_upload(
            titular, _make_rgba_png(240, 240), content_type="image/png", version=1
        )
        photo_id_2 = str(replaced_png["photo_id"])
        self.assertNotEqual(photo_id_2, photo_id)
        self.assertEqual(replaced_png["version"], 2)
        self.assertFalse(blob_file.exists())
        self.assertTrue(photo_blob_path(self.photos_dir, photo_id_2).is_file())

        replaced_webp = self._portal_upload(
            titular, _make_webp(200, 150), content_type="image/webp", version=2
        )
        self.assertEqual(replaced_webp["version"], 3)
        self.assertEqual(replaced_webp["width"], 200)
        self.assertEqual(replaced_webp["height"], 150)

        # Summary and portal private_view reflect current photo metadata.
        pview = self._portal_cmd(titular, "private_view")
        self.assertTrue(pview["has_photo"])
        self.assertEqual(pview["photo_id"], replaced_webp["photo_id"])
        self.assertEqual(pview["photo_version"], 3)
        ssum = self._staff_private("summary", cust_id, purpose="award_contact")
        self.assertTrue(ssum["has_photo"])
        self.assertEqual(ssum["photo_id"], replaced_webp["photo_id"])

    def test_permission_matrix_and_saved_url_invalidation(self) -> None:
        """Enforce strict owner/titular matrix and invalidate saved URLs on replace/logout/delete."""
        other_branch = self.branch("West")
        titular_a, cust_a = self._enroll_portal("31" * 8, "Photo Member A")
        titular_b, _ = self._enroll_portal("32" * 8, "Photo Member B")

        # Portal re-authentication is mandatory for photo prepare, delete, and confirm.
        self._portal_cmd(
            titular_a,
            "private_photo_prepare",
            401,
            password="wrong password value",
            version=0,
            confirmed=True,
        )

        first = self._portal_upload(
            titular_a, _make_webp(180, 180), content_type="image/webp", version=0
        )
        photo_1 = str(first["photo_id"])

        # Titular B cannot fetch A's photo URL even when knowing exact photo_id.
        self.assertEqual(
            titular_b.get(ROOT + f"account/photo/{photo_1}").status_code, 404
        )

        # Unauthenticated requests fail with 401.
        anon_portal = self.enterContext(
            TestClient(create_portal_app(self.photo_config), base_url=PORTAL)
        )
        self.assertEqual(
            anon_portal.get(ROOT + f"account/photo/{photo_1}").status_code, 401
        )
        anon_staff = self.connect(self.photo_config)
        self.assertEqual(
            anon_staff.get(PRIVATE_ROOT + f"photo/{photo_1}").status_code, 401
        )

        # Cross-origin cookie replay fails with 401.
        portal_cookie = titular_a.cookies["__Host-customer"]
        self.assertEqual(
            anon_staff.get(
                PRIVATE_ROOT + f"photo/{photo_1}",
                headers={"Cookie": f"__Host-commercial={portal_cookie}"},
            ).status_code,
            401,
        )

        # Non-owner staff roles are denied 403 on read, prepare, upload, delete, revalidate, history.
        staff_roles: dict[str, TestClient] = {}
        for role, branch in (
            ("admin", None),
            ("manager", self.branch_id),
            ("cashier", self.branch_id),
            ("seller", self.branch_id),
        ):
            self.change(
                "users",
                username=f"ph_{role}",
                role=role,
                branch_id=branch,
                password=PASSWORD,
            )
            staff_roles[role] = self.login(f"ph_{role}", settings=self.photo_config)
            self.assertFalse(
                staff_roles[role].get(ROOT + "me").json()["private_photos"]
            )

        for role, client in staff_roles.items():
            with self.subTest(role=role):
                self.assertEqual(
                    client.get(PRIVATE_ROOT + f"photo/{photo_1}").status_code, 403
                )
                self._staff_photo_prepare(cust_a, 403, client=client, version=1)
                self._staff_photo_upload(
                    "a" * 64,
                    _make_webp(),
                    content_type="image/webp",
                    client=client,
                    status=403,
                )
                self._staff_private(
                    "photo_delete",
                    cust_a,
                    403,
                    client=client,
                    version=1,
                    purpose="customer_request",
                    confirmed=True,
                )
                self._staff_private(
                    "photo_revalidate",
                    cust_a,
                    403,
                    client=client,
                    version=1,
                    request_evidence="in_person_verified",
                    titular_verified_in_person=True,
                )
                self._staff_private("photo_history", cust_a, 403, client=client)

        # Owner in same org can view thumbnail and view is audited.
        owner_read = self.owner_photo.get(
            PRIVATE_ROOT + f"photo/{photo_1}", params={"purpose": "award_contact"}
        )
        self.assertEqual(owner_read.status_code, 200)
        self.assertEqual(owner_read.headers["cache-control"], "no-store")
        self.assertEqual(owner_read.headers["x-content-type-options"], "nosniff")
        hist = self._staff_private("photo_history", cust_a)["items"]
        self.assertEqual(hist[0]["action"], "read")
        self.assertEqual(hist[0]["purpose"], "award_contact")

        # Cross-branch prepare returns 404.
        self._staff_photo_prepare(cust_a, 404, branch_id=other_branch, version=1)

        # Cross-organization owner gets 404 on exact photo_id.
        with self.db.transaction(write=True) as conn:
            store = Store(conn)
            owner = store.credentials(self.org, "owner")
            assert owner
            foreign_org = store.provision("ForeignOrg", "owner", owner["password_hash"])
        foreign_owner = self.login(org=foreign_org, settings=self.photo_config)
        self.assertEqual(
            foreign_owner.get(PRIVATE_ROOT + f"photo/{photo_1}").status_code, 404
        )

        # Employee who is also a customer keeps staff and portal photo access separated.
        emp_portal, emp_cust = self._enroll_portal("33" * 8, "StaffAsCustomer")
        emp_photo = self._portal_upload(
            emp_portal, _make_webp(140, 140), content_type="image/webp", version=0
        )["photo_id"]
        self.assertEqual(
            emp_portal.get(ROOT + f"account/photo/{emp_photo}").status_code, 200
        )
        self.assertEqual(
            staff_roles["manager"].get(PRIVATE_ROOT + f"photo/{emp_photo}").status_code,
            403,
        )

        # Saved URL invalidation on replace: old photo_1 returns 404 immediately on both apps.
        second = self._portal_upload(
            titular_a,
            _make_webp(160, 160, color=(10, 200, 10)),
            content_type="image/webp",
            version=1,
        )
        photo_2 = str(second["photo_id"])
        self.assertNotEqual(photo_2, photo_1)
        self.assertEqual(
            titular_a.get(ROOT + f"account/photo/{photo_1}").status_code, 404
        )
        self.assertEqual(
            self.owner_photo.get(PRIVATE_ROOT + f"photo/{photo_1}").status_code, 404
        )
        self.assertEqual(
            titular_a.get(ROOT + f"account/photo/{photo_2}").status_code, 200
        )

        # Saved URL and prepared upload token become invalid immediately on portal logout.
        prepared_before_logout = self._portal_cmd(
            titular_a,
            "private_photo_prepare",
            password=PASSWORD,
            version=2,
            confirmed=True,
        )["upload_token"]
        saved_portal_cookie = titular_a.cookies["__Host-customer"]
        self.assertEqual(titular_a.post(ROOT + "logout", json={}).status_code, 200)
        self.assertEqual(
            anon_portal.get(
                ROOT + f"account/photo/{photo_2}",
                headers={"Cookie": f"__Host-customer={saved_portal_cookie}"},
            ).status_code,
            401,
        )
        # Re-logging in cannot reuse the pre-logout upload token.
        relogin = titular_a.post(
            ROOT + "login", json=dict(number="31" * 8, password=PASSWORD)
        )
        self.assertEqual(relogin.status_code, 200)
        titular_a.headers["X-CSRF-Token"] = relogin.json()["csrf"]
        self._portal_upload(
            titular_a,
            _make_webp(),
            content_type="image/webp",
            status=403,
            token=str(prepared_before_logout),
        )

        # Saved URL and prepared upload token become invalid immediately on staff logout.
        temp_owner = self.login(settings=self.photo_config)
        owner_tok = str(
            self._staff_photo_prepare(cust_a, client=temp_owner, version=2)[
                "upload_token"
            ]
        )
        saved_staff_cookie = temp_owner.cookies["__Host-commercial"]
        self.assertEqual(temp_owner.post(ROOT + "logout", json={}).status_code, 204)
        self.assertEqual(
            anon_staff.get(
                PRIVATE_ROOT + f"photo/{photo_2}",
                headers={"Cookie": f"__Host-commercial={saved_staff_cookie}"},
            ).status_code,
            401,
        )
        # New owner session cannot use the logged-out session's upload token.
        self._staff_photo_upload(
            owner_tok, _make_webp(), content_type="image/webp", status=403
        )

        # Deletion invalidates saved URL on both apps and removes encrypted blob.
        self._portal_cmd(
            titular_a,
            "private_photo_delete",
            401,
            password="wrong password value",
            version=2,
            confirmed=True,
        )
        self._portal_cmd(
            titular_a,
            "private_photo_delete",
            password=PASSWORD,
            version=2,
            confirmed=True,
        )
        self.assertEqual(
            titular_a.get(ROOT + f"account/photo/{photo_2}").status_code, 404
        )
        self.assertEqual(
            self.owner_photo.get(PRIVATE_ROOT + f"photo/{photo_2}").status_code, 404
        )
        self.assertFalse(photo_blob_path(self.photos_dir, photo_2).exists())

    def test_assisted_upload_idempotency_rate_limit_and_quota(self) -> None:
        """Support standalone photos without phone/portal, idempotent retries, rate limits, and quota."""
        enrolled = self.owner_photo.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="enroll",
                branch_id=self.branch_id,
                name="NoPhone Photo Member",
                language="es-UY",
                consent=True,
                visits=False,
            ),
        )
        self.assertEqual(enrolled.status_code, 200, enrolled.text)
        cust_id = str(enrolled.json()["id"])

        # Missing explicit photo authorization or in-person verification is rejected.
        self._staff_photo_prepare(cust_id, 422, photo_authorized=False)
        self._staff_photo_prepare(cust_id, 422, titular_verified_in_person=False)

        prep = self._staff_photo_prepare(cust_id, version=0)
        token = str(prep["upload_token"])
        img = _make_rgba_png(220, 220)
        idem = str(uuid4())

        # Concurrent identical retry with same Idempotency-Key returns one consistent photo_id.
        def send_upload(_: int) -> Row:
            return self._staff_photo_upload(
                token, img, content_type="image/png", key=idem
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(send_upload, range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]["version"], 1)
        self.assertTrue(results[0]["assisted_pending"])

        # Conflicting bytes with the same Idempotency-Key fail with 409.
        self._staff_photo_upload(
            token,
            _make_rgba_png(220, 220, (200, 40, 40, 255)),
            content_type="image/png",
            key=idem,
            status=409,
        )
        # Reusing consumed token with a fresh Idempotency-Key fails with 403.
        self._staff_photo_upload(token, img, content_type="image/png", status=403)

        # Standalone photo appears in summary even when no text private profile exists.
        summary = self._staff_private("summary", cust_id, purpose="customer_request")
        self.assertFalse(summary["exists"])
        self.assertTrue(summary["has_photo"])
        self.assertEqual(summary["photo_id"], results[0]["photo_id"])
        self.assertTrue(summary["photo_assisted_pending"])

        # Titular confirmation clears assisted_pending on a portal customer.
        titular_c, cust_c = self._enroll_portal("41" * 8, "Assisted Portal Member")
        prep_c = self._staff_photo_prepare(cust_c, version=0)
        up_c = self._staff_photo_upload(
            str(prep_c["upload_token"]), _make_webp(), content_type="image/webp"
        )
        self.assertTrue(up_c["assisted_pending"])
        confirmed = self._portal_cmd(
            titular_c,
            "private_photo_confirm",
            password=PASSWORD,
            version=1,
            confirmed=True,
        )
        self.assertFalse(confirmed["assisted_pending"])
        self.assertEqual(confirmed["version"], 2)

        # Per-customer hourly upload rate limit (5 uploads/replaces max per hour).
        for next_ver in range(1, private_photo.MAX_UPLOADS_PER_HOUR):
            p = self._staff_photo_prepare(cust_id, version=next_ver)
            self._staff_photo_upload(
                str(p["upload_token"]), _make_webp(), content_type="image/webp"
            )
        rate_err = self._staff_photo_prepare(
            cust_id, 429, version=private_photo.MAX_UPLOADS_PER_HOUR
        )
        self.assertEqual(rate_err["detail"], "rate_limited")

        # Organization disk quota rejects upload cleanly (507) without leaving orphan files.
        titular_q, _ = self._enroll_portal("42" * 8, "Quota Member")
        before_files = set(self.photos_dir.rglob("*.enc"))
        prep_q = self._portal_cmd(
            titular_q,
            "private_photo_prepare",
            password=PASSWORD,
            version=0,
            confirmed=True,
        )
        with patch.object(
            private_photo,
            "_check_org_quota",
            side_effect=Refusal(507, "photo_quota_exceeded"),
        ):
            quota_err = self._portal_upload(
                titular_q,
                _make_webp(),
                content_type="image/webp",
                status=507,
                token=str(prep_q["upload_token"]),
            )
            self.assertEqual(quota_err["detail"], "photo_quota_exceeded")
        self.assertEqual(set(self.photos_dir.rglob("*.enc")), before_files)

    def test_crypto_tamper_rotation_orphans_lifecycle_and_restore(self) -> None:
        """Verify missing key, AAD swap, key rotation, orphan pruning, close/erase, and restore."""
        self.prepare()
        titular_a, cust_a = self._enroll_portal(
            "51" * 8, "Crypto Photo A", join_loyalty=True
        )
        titular_b, cust_b = self._enroll_portal(
            "52" * 8, "Crypto Photo B", join_loyalty=True
        )

        # Create profile + photo for A, photo only for B.
        self._portal_cmd(
            titular_a,
            "private_update",
            password=PASSWORD,
            version=0,
            greeting_name="PhotoAlpha",
            email="alpha@example.test",
        )
        up_a = self._portal_upload(
            titular_a, _make_jpeg_with_exif_gps(), content_type="image/jpeg", version=0
        )
        photo_a = str(up_a["photo_id"])
        up_b = self._portal_upload(
            titular_b, _make_rgba_png(), content_type="image/png", version=0
        )
        photo_b = str(up_b["photo_id"])

        # Missing encryption key fails closed on photo read/prepare without breaking checkout or delete.
        no_key_cfg = self.photo_config.model_copy(
            update=dict(private_keyring=None, private_keyring_file=None)
        )
        owner_no_key = self.login(settings=no_key_cfg)
        self.assertEqual(
            owner_no_key.get(PRIVATE_ROOT + f"photo/{photo_a}").status_code, 503
        )
        self.assertEqual(
            owner_no_key.get(PRIVATE_ROOT + f"photo/{photo_a}").json()["detail"],
            "encryption_key_unavailable",
        )
        self._staff_photo_prepare(cust_a, 503, client=owner_no_key, version=1)

        # Key rotation CLI: k1 cannot be retired until photos are rotated with --photos-dir.
        cli = [sys.executable, "-m", "commercial.admin"]
        subprocess.run(
            [*cli, "add-private-key", str(self.key_file), "k2", "--activate"],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        # Rotate without --photos-dir refuses when photos need rotation.
        no_photos_rot = subprocess.run(
            [
                *cli,
                "rotate-private-keys",
                str(self.settings.database),
                str(self.key_file),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(no_photos_rot.returncode, 0)

        # Rotate both profiles and photos cleanly.
        rot = subprocess.run(
            [
                *cli,
                "rotate-private-keys",
                str(self.settings.database),
                str(self.key_file),
                "--photos-dir",
                str(self.photos_dir),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertIn("Rotated 1 profiles", rot.stdout)
        self.assertIn("and 2 photos", rot.stdout)

        # Retiring k1 now succeeds and both photos decrypt under k2 with fresh opaque photo_ids.
        subprocess.run(
            [
                *cli,
                "retire-private-key",
                str(self.key_file),
                str(self.settings.database),
                "k1",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        new_photo_a = str(self._portal_cmd(titular_a, "private_view")["photo_id"])
        new_photo_b = str(self._portal_cmd(titular_b, "private_view")["photo_id"])
        self.assertNotEqual(new_photo_a, photo_a)
        self.assertNotEqual(new_photo_b, photo_b)
        self.assertFalse(photo_blob_path(self.photos_dir, photo_a).exists())
        self.assertFalse(photo_blob_path(self.photos_dir, photo_b).exists())
        self.assertEqual(
            titular_a.get(ROOT + f"account/photo/{photo_a}").status_code, 404
        )
        self.assertEqual(
            titular_a.get(ROOT + f"account/photo/{new_photo_a}").status_code, 200
        )

        # Orphan blob and stale temp file pruning via CLI.
        orphan_dir = self.photos_dir / "ff"
        orphan_dir.mkdir(parents=True, exist_ok=True)
        orphan_blob = orphan_dir / ("ff" * 16 + ".enc")
        orphan_blob.write_bytes(b"orphaned-ciphertext")
        stale_tmp = orphan_dir / ".photo-crash.tmp"
        stale_tmp.write_bytes(b"partial-temp")
        prune = subprocess.run(
            [
                *cli,
                "prune-private-photos",
                str(self.settings.database),
                str(self.photos_dir),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertIn("removed orphans: 1", prune.stdout)
        self.assertIn("removed temp files: 1", prune.stdout)
        self.assertIn("missing files: 0", prune.stdout)
        self.assertFalse(orphan_blob.exists())
        self.assertFalse(stale_tmp.exists())
        self.assertTrue(photo_blob_path(self.photos_dir, new_photo_a).is_file())

        # AAD swap attack: copying A's blob/nonce/sha256 to B fails authentication cleanly (503).
        blob_a_bytes = photo_blob_path(self.photos_dir, new_photo_a).read_bytes()
        blob_b_path = photo_blob_path(self.photos_dir, new_photo_b)
        with self.db.transaction(write=True) as conn:
            row_a = conn.execute(
                "SELECT key_id, nonce, sha256 FROM customer_private_photo WHERE customer_id=?",
                (cust_a,),
            ).fetchone()
            row_b_orig = conn.execute(
                "SELECT key_id, nonce, sha256 FROM customer_private_photo WHERE customer_id=?",
                (cust_b,),
            ).fetchone()
            conn.execute(
                "UPDATE customer_private_photo SET key_id=?, nonce=?, sha256=? WHERE customer_id=?",
                (row_a["key_id"], row_a["nonce"], row_a["sha256"], cust_b),
            )
        blob_b_path.write_bytes(blob_a_bytes)
        swapped = titular_b.get(ROOT + f"account/photo/{new_photo_b}")
        self.assertEqual(swapped.status_code, 503)
        self.assertEqual(swapped.json()["detail"], "private_data_corrupt")

        # Restore B's original blob & metadata, then test missing file on disk -> 503 photo_unavailable.
        with self.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE customer_private_photo SET key_id=?, nonce=?, sha256=? WHERE customer_id=?",
                (
                    row_b_orig["key_id"],
                    row_b_orig["nonce"],
                    row_b_orig["sha256"],
                    cust_b,
                ),
            )
        blob_b_path.unlink()
        missing = titular_b.get(ROOT + f"account/photo/{new_photo_b}")
        self.assertEqual(missing.status_code, 503)
        self.assertEqual(missing.json()["detail"], "photo_unavailable")

        # Even with missing disk file AND missing key, owner delete succeeds so erasure never blocks.
        self._staff_private(
            "photo_delete",
            cust_b,
            client=owner_no_key,
            version=1,
            purpose="customer_request",
            confirmed=True,
        )
        # Re-upload a fresh photo for B so we can verify staff close + erase cleanup.
        blob_b_fresh = self._portal_upload(
            titular_b, _make_rgba_png(), content_type="image/png", version=0
        )["photo_id"]
        self.assertTrue(photo_blob_path(self.photos_dir, str(blob_b_fresh)).is_file())

        # Backup & restore before closing A: verify revalidation_required blocks silent photo serving.
        self._portal_cmd(
            titular_a,
            "private_photo_prepare",
            password=PASSWORD,
            version=1,
            confirmed=True,
        )
        snapshot = Path(self.directory) / "photo-snap.db"
        restored = Path(self.directory) / "photo-restored.db"
        self.db.backup(snapshot)
        Database(snapshot).restore(restored)
        restored_cfg = self.photo_config.model_copy(update=dict(database=restored))
        restored_owner = self.login(settings=restored_cfg)

        with Database(restored).transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM customer_private_photo_grant"
                ).fetchone()[0],
                0,
            )
        rs_sum = self._staff_private(
            "summary", cust_a, client=restored_owner, purpose="customer_request"
        )
        self.assertTrue(rs_sum["has_photo"])
        self.assertTrue(rs_sum["photo_revalidation_required"])
        self.assertIsNone(rs_sum["photo_id"])
        self.assertEqual(
            restored_owner.get(PRIVATE_ROOT + f"photo/{new_photo_a}").status_code, 409
        )
        with Database(restored).transaction(write=True) as conn:
            conn.execute("DELETE FROM sales_freeze")
            conn.execute("UPDATE customer SET active=1 WHERE id=?", (cust_a,))
        reval_blocked = restored_owner.get(PRIVATE_ROOT + f"photo/{new_photo_a}")
        self.assertEqual(reval_blocked.status_code, 409)
        self.assertEqual(reval_blocked.json()["detail"], "revalidation_required")

        # Owner explicit photo revalidation clears the hold and restores access.
        self._staff_private(
            "photo_revalidate",
            cust_a,
            client=restored_owner,
            version=2,
            request_evidence="in_person_verified",
            titular_verified_in_person=True,
        )
        self.assertEqual(
            restored_owner.get(PRIVATE_ROOT + f"photo/{new_photo_a}").status_code, 200
        )

        # AI chat, sales reports, and customer lookup never leak photo_id or EXIF sentinels.
        for question in ("sales", "repeat", "expiry"):
            ai_reply = self.owner_photo.post(
                ROOT + "sales/ask",
                json=dict(
                    branch_id=self.branch_id,
                    conversation=uuid4().hex,
                    question=question,
                ),
            )
            self.assertEqual(ai_reply.status_code, 200)
            for sentinel in (new_photo_a, EXIF_CAMERA_SENTINEL, EXIF_DESC_SENTINEL):
                self.assertNotIn(sentinel, ai_reply.text)

        # Rights exports include photo metadata and sanitized photo events without actor_id.
        p_export = self._portal_cmd(titular_a, "private_export", password=PASSWORD)
        self.assertTrue(p_export["private_photo"]["has_photo"])
        self.assertEqual(p_export["private_photo"]["photo_id"], new_photo_a)
        self.assertTrue(p_export["private_photo_events"])
        for evt in p_export["private_photo_events"]:
            self.assertNotIn("actor_id", evt)

        # Clearing private profile also purges the associated photo row and file.
        self._portal_cmd(
            titular_a,
            "private_clear",
            password=PASSWORD,
            version=1,
            confirmed=True,
        )
        self.assertFalse(photo_blob_path(self.photos_dir, new_photo_a).exists())
        self.assertFalse(self._portal_cmd(titular_a, "private_view")["has_photo"])

        # Portal close immediately purges B's photo file and logs purge_close; staff erase cascades events.
        self._portal_cmd(titular_b, "close", confirmed=True, password=PASSWORD)
        self.assertFalse(photo_blob_path(self.photos_dir, str(blob_b_fresh)).exists())
        b_hist = self._staff_private("photo_history", cust_b)["items"]
        self.assertEqual(b_hist[0]["action"], "purge_close")

        b_ver = self.owner_photo.post(
            ROOT + "customers/read",
            json=dict(action="history", branch_id=self.branch_id, id=cust_b),
        ).json()["profile"]["version"]
        self.owner_photo.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="close", branch_id=self.branch_id, id=cust_b, version=b_ver
            ),
        )
        self.owner_photo.post(
            ROOT + "customers/write",
            headers={"Idempotency-Key": str(uuid4())},
            json=dict(
                action="erase", branch_id=self.branch_id, id=cust_b, version=b_ver + 1
            ),
        )
        with self.db.transaction() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM customer_private_photo_event WHERE customer_id=?",
                    (cust_b,),
                ).fetchone()[0],
                0,
            )
        audit_text = json.dumps(self.owner_photo.get(ROOT + "audit").json()["items"])
        self.assertNotIn(cust_b, audit_text)
        self.assertNotIn(EXIF_CAMERA_SENTINEL, audit_text)
