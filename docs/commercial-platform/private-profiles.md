# Private Customer Profiles (Encrypted Extension)

Status: **Implemented and locally tested** (Branch `02`, `codex/customer-private-profile`).
Not yet enabled for live operations: real-world activation requires local legal review, customer-facing privacy notices, key custody procedures, and explicit owner opt-in.

## 1. Architecture and Isolation

The base branch customer registry (`customer` table and `commercial/customer_inputs.py`) remains strictly alias-and-language only. Optional private contact details are stored in an isolated extension added in schema revision `15` (`commercial/migrations/015_private_profile.sql`):

- `customer_private_profile`: linked 1:1 to `customer(organization_id, branch_id, id)` with `ON DELETE CASCADE`. All personal text fields (`greeting_name`, `given_name`, `family_name`, E.164 `phone`, `email`, `timezone`) live exclusively inside an AES-256-GCM ciphertext blob. Only non-PII capability and version columns (`profile_ref`, `key_id`, `version`, `phone_version`, `email_version`, `has_phone`, `has_email`, `whatsapp_available`, `preferred_channel`, `revalidation_required`, `assisted_pending`) sit outside the ciphertext.
- `customer_private_event`: erasable subject-level access and mutation log recording actor kind, action, purpose, structured evidence code, and touched field names (never values). Cascades on customer erasure.
- Immutable staff `audit` logs record only opaque `profile_ref` (a random 32-hex identifier distinct from `customer_id`) or `branch_id`, never `customer_id` or contact values.

## 2. Encryption, Key Custody, and Rotation

- **Cipher**: AES-256-GCM via the maintained `cryptography` library with a fresh 96-bit CSPRNG nonce per write.
- **Key derivation**: Per-purpose 256-bit subkeys derived via HKDF-SHA256 (`commercial-private-profile-v1:<key_id>`).
- **AAD binding**: Associated Authenticated Data binds every ciphertext row to `[enc_version, organization_id, branch_id, customer_id, record_type, key_id]`, preventing cross-customer, cross-branch, cross-organization, or cross-key substitution.
- **Separation**: Configure `private_profiles: true` alongside an external `private_keyring_file` (recommended, `0600` ACL, separate from `store.db` and `Settings.secret`) or inline `private_keyring`. Reusing `Settings.secret` is rejected.
- **Fail-closed missing key behavior**: If `private_profiles` is enabled and no key (or a historical `key_id`) is available, private reads and writes fail closed with HTTP `503` (`encryption_key_unavailable`) without modifying encrypted rows, without crashing startup, and without disrupting checkout (`sales`), basic `customer` lookup, campaign delivery, or private data erasure (`clear` / `close`).
- **Host-operator boundary**: Encryption protects stored SQLite files, backups, stolen disks, and logical separation. A compromised administrator with live access to both running process memory and the host keyring file can decrypt active data.

### Offline Keyring CLI (`commercial.admin`)

Run with the commercial service stopped:

```bash
python -m commercial.admin init-private-keyring /secure/path/private-keyring.json --key-id k1
python -m commercial.admin add-private-key /secure/path/private-keyring.json k2 --activate
python -m commercial.admin rotate-private-keys /var/lib/commercial/store.db /secure/path/private-keyring.json
python -m commercial.admin retire-private-key /secure/path/private-keyring.json /var/lib/commercial/store.db k1
```

Key material is never printed to standard output. `retire-private-key` refuses to remove the active key or any key still referenced in `customer_private_profile`.

## 3. Authorization and Endpoints

| Surface | Allowed Actor | Actions | Controls |
| --- | --- | --- | --- |
| Staff `POST /api/v1/customers/private/read` | Organization `owner` with verified branch scope | `summary` (masked), `reveal` (explicit unmasked phone/email), `export`, `history` | `private_profiles=true`, CSRF, same-origin, `no-store`; `manager`, `admin`, `cashier`, `seller`, cross-branch, cross-org denied |
| Staff `POST /api/v1/customers/private/write` | Organization `owner` with verified branch scope | `assisted_upsert`, `log_copy`, `clear`, `revalidate` | `Idempotency-Key` with non-PII receipts only; `assisted_upsert` requires `request_evidence` and `titular_verified_in_person=true` and can never set verification or consent flags |
| Portal `POST /api/v1/account` | Authenticated titular (`__Host-customer` + CSRF) | `private_view`, `private_update`, `private_confirm`, `private_clear`, `private_export` | `Auth.recheck` fresh password required for `private_update`, `private_confirm`, `private_clear`, `private_export`; zero client-provided `customer_id` |

## 4. Lifecycle, Rights Export, and Recovery

- **Phone and email**: Phones require explicit international E.164 (`+...`) or an explicit country code (`phone_country`, tested with `UY`/`+598`, `+54`, `+1` without hardcoding any default country). Emails preserve distinct local parts verbatim (case, dots, `+tags`) and lowercase only the ASCII domain. Changing a phone or email increments `phone_version` or `email_version`.
- **Rights export**: Staff `sales/read` (`rights`), staff `customers/private/read` (`export`), and portal `private_export` include branch-scoped `campaign_award` records while strictly omitting secret redemption `proof` tokens and staff `actor_id` values.
- **Closure and erasure**: Closing a customer (`customers/write` `close` or portal `close`) immediately purges `customer_private_profile` ciphertext and logs `purge_close` while retaining anonymous economic evidence (`sales_entry`, `campaign_award`). Erasing a customer (`customers/write` `erase`) cascade-deletes all private events.
- **Backup restore**: `commercial.db restore` sets `revalidation_required=1` on all restored private profiles, logs `restore_flag`, revokes all sessions, and activates `sales_freeze`. Contact reveal and assisted edits stay blocked until the freeze is cleared and explicit revalidation completes.
