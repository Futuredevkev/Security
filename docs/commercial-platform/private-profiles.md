# Private Customer Profiles and Photos (Encrypted Extension)

Status: **Implemented and locally tested** (Branch `02`, `codex/customer-private-profile`, and Branch `03`, `codex/customer-private-photo`).
Not yet enabled for live operations: real-world activation requires local legal review, customer-facing privacy notices, key custody procedures, and explicit owner opt-in.

## 1. Architecture and Isolation

The base branch customer registry (`customer` table and `commercial/customer_inputs.py`) remains strictly alias-and-language only. Optional private contact details and voluntary profile thumbnails are stored in an isolated encrypted extension added in schema revisions `15` and `16` (`commercial/migrations/015_private_profile.sql`, `commercial/migrations/016_private_photo.sql`):

- `customer_private_profile`: linked 1:1 to `customer(organization_id, branch_id, id)` with `ON DELETE CASCADE`. All personal text fields (`greeting_name`, `given_name`, `family_name`, E.164 `phone`, `email`, `timezone`) live exclusively inside an AES-256-GCM ciphertext blob. Only non-PII capability and version columns (`profile_ref`, `key_id`, `version`, `phone_version`, `email_version`, `has_phone`, `has_email`, `whatsapp_available`, `preferred_channel`, `revalidation_required`, `assisted_pending`) sit outside the ciphertext.
- `customer_private_event`: erasable subject-level access and mutation log recording actor kind, action, purpose, structured evidence code, and touched field names (never values). Cascades on customer erasure.
- `customer_private_photo`: linked 1:1 to `customer(organization_id, branch_id, id)` with `ON DELETE CASCADE` (independent of text contact fields so a customer without phone or email can still maintain an optional photo). Stores only opaque random `photo_id` (rotated on every replace and key rotation), `key_id`, `nonce`, dimensions, `content_type`, `byte_size`, ciphertext `sha256`, `version`, and revalidation flags. Encrypted thumbnail bytes live outside all web static directories in `Settings.private_photos_dir/<photo_id[:2]>/<photo_id>.enc` with `0600` permissions.
- `customer_private_photo_grant` and `customer_private_photo_event`: short-lived (120 s), session-bound, single-use upload grants and erasable subject-level photo lifecycle logs.
- Immutable staff `audit` logs record only opaque `profile_ref`, opaque `photo_id`, or `branch_id`, never `customer_id`, contact values, or image payloads.

## 2. Encryption, Key Custody, and Rotation

- **Cipher**: AES-256-GCM via the maintained `cryptography` library with a fresh 96-bit CSPRNG nonce per write.
- **Key derivation**: Per-purpose 256-bit subkeys derived via HKDF-SHA256 (`commercial-private-profile-v1:<key_id>` for profiles and `commercial-private-photo-v1:<key_id>` for photos).
- **AAD binding**: Associated Authenticated Data binds every ciphertext row to `[enc_version, organization_id, branch_id, customer_id, record_type, key_id]` (`record_type="profile"` for text profiles and `record_type="photo:<photo_id>"` for thumbnails), preventing cross-customer, cross-branch, cross-organization, cross-version, or cross-key substitution.
- **Separation**: Configure `private_profiles: true` alongside an external `private_keyring_file` (recommended, `0600` ACL, separate from `store.db` and `Settings.secret`) or inline `private_keyring`, plus an optional `private_photos_dir` (absolute path strictly outside `store.db`, keyring paths, and `commercial/web/`). Reusing `Settings.secret` is rejected.
- **Fail-closed missing key behavior**: If `private_profiles` is enabled and no key (or a historical `key_id`) is available, private reads, writes, and thumbnail serving fail closed with HTTP `503` (`encryption_key_unavailable`) without modifying encrypted rows or blobs, without crashing startup, and without disrupting checkout (`sales`), basic `customer` lookup, campaign delivery, or private data deletion (`clear` / `photo_delete` / `close`).
- **Host-operator boundary**: Encryption protects stored SQLite files, photo blobs, backups, stolen disks, and logical separation. A compromised administrator with live access to both running process memory and the host keyring file can decrypt active data.

### Offline Keyring and Photo Maintenance CLI (`commercial.admin`)

Run with the commercial service stopped:

```bash
python -m commercial.admin init-private-keyring /secure/path/private-keyring.json --key-id k1
python -m commercial.admin add-private-key /secure/path/private-keyring.json k2 --activate
python -m commercial.admin rotate-private-keys /var/lib/commercial/store.db /secure/path/private-keyring.json --photos-dir /var/lib/commercial/private-photos
python -m commercial.admin retire-private-key /secure/path/private-keyring.json /var/lib/commercial/store.db k1
python -m commercial.admin prune-private-photos /var/lib/commercial/store.db /var/lib/commercial/private-photos
```

Key material is never printed to standard output. `rotate-private-keys` writes a fresh `photo_id` ciphertext file before committing the updated database row and unlinks the prior blob only after commit, keeping database and disk state crash-safe. `retire-private-key` refuses to remove the active key or any key still referenced in `customer_private_profile` or `customer_private_photo`. `prune-private-photos` removes unreferenced `.enc` blobs and stale `.tmp` files and reports any missing active files without silently dropping database records.

## 3. Voluntary Private Photos

- **Voluntary only, zero biometrics or CCTV**: Photos are uploaded exclusively by the authenticated titular or by an authorized owner with explicit customer authorization (`photo_authorized=true`, `titular_verified_in_person=true`, and structured `request_evidence`). Camera frames, automatic captures, face detection, face comparison, embeddings, employee cross-matching, and arbitrary URL fetches are prohibited and absent. Photos are never required to participate in campaigns or redeem awards.
- **Strict sanitization and bounds**: Binary uploads are restricted strictly to `PUT /api/v1/account/photo` (portal) and `PUT /api/v1/customers/private/photo` (staff) after preparing a short-lived (120 s), session-bound, single-use upload token. Limits enforced server-side:
  - Raw body cap: `2 MiB` (`Content-Length` verified in middleware and streaming reader; `Transfer-Encoding` rejected).
  - Allowed input MIME and Pillow decoder allowlist: `JPEG`, `PNG`, `WEBP` (MIME must match real decoded header; animated multi-frame images, SVG, HTML, polyglots, corrupt files, and extreme >8:1 aspect ratios rejected with `422`).
  - Source dimensions: `32..4096` px per side, `<= 16,000,000` total pixels, guarded against decompression bombs and bounded by a 2-slot decode semaphore (`429` if saturated).
  - Orientation and metadata removal: EXIF orientation is transposed via `ImageOps.exif_transpose`, alpha is composited cleanly onto RGB, pixels are copied into a fresh `Image.new("RGB", ...)` buffer, resized with Lanczos to `<= 320x320`, and re-encoded to clean WebP (`<= 128 KiB` encrypted) stripping 100% of EXIF, GPS, XMP, ICC, and comment metadata. Original bytes are discarded immediately.
  - Rate and disk limits: max 5 uploads/replaces per customer per rolling hour (`429`), disk reserve (`min_free_mb`) checked on both database and photo storage mounts (`503`), and configurable per-organization byte quota (`private_photo_quota_mb`, default `64 MiB`, returning `507`).
- **Authenticated non-cached delivery**: Thumbnails are served only via `GET /api/v1/account/photo/{photo_id}` (titular own photo only) and `GET /api/v1/customers/private/photo/{photo_id}` (scoped owner only, audited) with `Cache-Control: no-store`, `Pragma: no-cache`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and `Cross-Origin-Resource-Policy: same-origin`. Rotating `photo_id` on every replace and checking active session state ensures saved URLs immediately stop working (`401`/`404`) on logout, role revocation, replacement, or deletion.

## 4. Authorization and Endpoints

| Surface | Allowed Actor | Actions | Controls |
| --- | --- | --- | --- |
| Staff `POST /api/v1/customers/private/read` | Organization `owner` with verified branch scope | `summary` (masked + photo status), `reveal` (explicit unmasked phone/email), `export`, `history`, `photo_history` | `private_profiles=true`, CSRF, same-origin, `no-store`; `manager`, `admin`, `cashier`, `seller`, cross-branch, cross-org denied |
| Staff `POST /api/v1/customers/private/write` | Organization `owner` with verified branch scope | `assisted_upsert`, `log_copy`, `clear`, `revalidate`, `photo_delete`, `photo_revalidate` | `Idempotency-Key` with non-PII receipts only; `assisted_upsert` requires `request_evidence` and `titular_verified_in_person=true` and can never set verification or consent flags |
| Staff `POST /api/v1/customers/private/photo/prepare`, `PUT /api/v1/customers/private/photo`, `GET /api/v1/customers/private/photo/{photo_id}` | Organization `owner` with verified branch scope | Prepare single-use upload grant, upload/replace sanitized photo, view audited thumbnail | `photo_authorized=true`, `titular_verified_in_person=true`, session-bound token, `Idempotency-Key`, `no-store`, `nosniff`, `same-origin` |
| Portal `POST /api/v1/account` | Authenticated titular (`__Host-customer` + CSRF) | `private_view`, `private_update`, `private_confirm`, `private_clear`, `private_export`, `private_photo_prepare`, `private_photo_delete`, `private_photo_confirm` | `Auth.recheck` fresh password required for all mutations and export; zero client-provided `customer_id` |
| Portal `PUT /api/v1/account/photo`, `GET /api/v1/account/photo/{photo_id}` | Authenticated titular (`__Host-customer`) | Upload/replace own sanitized photo (with CSRF + upload token), view own thumbnail | Strictly scoped to session `customer_id`, `no-store`, `nosniff`, `same-origin` |

## 5. Lifecycle, Rights Export, and Recovery

- **Phone and email**: Phones require explicit international E.164 (`+...`) or an explicit country code (`phone_country`, tested with `UY`/`+598`, `+54`, `+1` without hardcoding any default country). Emails preserve distinct local parts verbatim (case, dots, `+tags`) and lowercase only the ASCII domain. Changing a phone or email increments `phone_version` or `email_version`.
- **Rights export**: Staff `sales/read` (`rights`), staff `customers/private/read` (`export`), and portal `private_export` include branch-scoped `campaign_award` records, private photo metadata, and sanitized photo events while strictly omitting secret redemption `proof` tokens and staff `actor_id` values.
- **Closure, clear, and erasure**: Clearing a private profile (`clear`) or closing a customer (`customers/write` `close` or portal `close`) immediately purges `customer_private_profile`, `customer_private_photo`, active upload grants, and the encrypted photo blob on disk (post-commit) while retaining anonymous economic evidence (`sales_entry`, `campaign_award`). Erasing a customer (`customers/write` `erase`) cascade-deletes all private profile and photo events and unlinks any remaining blob.
- **Backup restore**: `commercial.db restore` deletes all pending `customer_private_photo_grant` rows, sets `revalidation_required=1` on all restored private profiles and photos, logs `restore_flag`, revokes all sessions, and activates `sales_freeze`. Contact reveal, assisted edits, and photo serving stay blocked until the freeze is cleared and explicit revalidation completes.
