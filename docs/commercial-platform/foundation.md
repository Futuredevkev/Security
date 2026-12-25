# Phase 1 local administration runbook

This executable foundation is independent of the NVR. Run one process per local deployment with a dedicated database and HTTPS hostname. The setup screen enrolls a single organization and owner. Run separate deployments for unrelated businesses. Multiple businesses and branches can belong to one organization. Cross-organization database isolation is tested as defense in depth, not a hosted SaaS provisioning workflow.

## Prepare

Use a private directory outside the repository for configuration, database, and snapshots. Grant only the service account and recovery administrators access. On Windows restrict inherited ACLs before generating any secrets. On Linux use a private service account and directories with mode 0700. Use a local filesystem supporting SQLite WAL and hard links. Reserve recording capacity independently. Never mount NVR data into this process.

From the repository root, use a dedicated Python 3.11 environment with SQLite 3.37 or newer. Build with Node 24 and npm. The frontend imports existing UI primitives, theme files, and fonts by relative path, so keep the original web source available at build time. The compiled distribution has no runtime dependency on the NVR UI.

```powershell
py -3.11 -m venv ..\commerce-env
$python = (Resolve-Path ..\commerce-env\Scripts\python.exe).Path
& $python -m pip install -r commercial/requirements.txt
npm.cmd --prefix commercial/web ci
npm.cmd --prefix commercial/web run build
```

Use an existing trusted certificate for a private DNS name. Replace example paths, hostname, and port consistently. The initialization command creates a new private file exclusively and generates independent random secrets. It refuses an existing database. Keep the JSON file out of version control and logs.

```powershell
& $python -m commercial.admin init D:\CommerceData\private.json D:\CommerceData\store.db https://commerce.example.test:8765
& $python -m commercial D:\CommerceData\private.json --cert D:\CommerceData\server.pem --key D:\CommerceData\server.key --port 8765
```

Default bind is 127.0.0.1. For an authorized private LAN, choose a specific interface with --host, a trusted certificate matching the origin, and an appropriate firewall. Plain loopback operation is only for an HTTPS reverse proxy on the same host. Preserve Host and Origin, forward only to this dedicated upstream, and set body, rate, and connection limits. Do not trust identity headers. Exclude the standard port 443 from the public origin and omit trailing slashes. Keep the host separate from Frigate and the public Internet.

The optional [systemd example](../../commercial/deployment/commercial.service) assumes a dedicated commerce user, checkout at /opt/commerce, virtual environment at /opt/commerce/.venv, configuration at /etc/commerce/private.json, writable data under /var/lib/commerce, and a local TLS gateway. Its CPU, memory, task, and I/O limits are starting points to validate on the target host. Confirm cgroup support and service permissions before enabling it. This unit has not been deployed or tested on Linux.

## Enroll and operate

1. Visit the configured HTTPS origin. Obtain setup_token privately from the generated configuration. Enter the organization name and owner username and a unique password of 12 to 128 characters. Usernames are case-insensitive ASCII letters, digits, underscores, periods, and hyphens, 3 to 64 characters.
2. Save the displayed organization ID privately for staff login. If enrollment was interrupted after commit, check the existing organization ID with a trusted local read-only query against the commercial database. Do not reinitialize the database. Remove setup_token from the private file after enrollment and restart. Setup is locked once an organization exists.
3. Confirm the initial currency UYU and time zone America/Montevideo. Supported currencies are UYU, USD, ARS, BRL, and EUR. Create a business, branch, installation, and register in that order. An installation and register each belong directly to a branch. Names can change. Parent relationships remain fixed. There is no destructive entity removal.
4. Grant staff the minimum needed role. Use the staff screen to revoke access or change passwords. A grant change invalidates the affected sessions and cached administrative receipts. Owner recovery uses the trusted local console.
5. Review System health and Audit. Refresh to see new data. Disk figures are in MiB. Database size excludes WAL, sidecars, and snapshots. Health readiness reflects storage access and reserve. Inspect MQTT independently. An online broker cannot prove complete observation.

| Role | Phase 1 authority |
| --- | --- |
| Owner | Change organization settings, manage hierarchy and non-owner staff, inspect diagnostics and audit, and control the provisioned observer |
| Admin | Manage hierarchy and managers/cashiers, inspect diagnostics and audit. Cannot edit owner, administrators, organization defaults, or observer authorization |
| Manager | Read assigned branch, its business, registers, installations, and branch audit |
| Cashier | Read assigned branch, business, and registers only |

All roles use the commercial session exclusively. This phase grants no camera permissions and implements no purchase or points functionality.

## Optional MQTT 5 observation

Leave mqtt absent unless the installation is authorized for the entire source prefix. Configure a dedicated broker account with read-only subscription to the exact events topic and no command publication rights. Enforce packet limits at the broker. Confirm MQTT 5 support before use. A camera filter is applied after receipt. It cannot narrow what the broker sends on a shared topic.

Stop the commercial process. Add a top-level mqtt object to private.json using the following fields. Restart and have the owner confirm activation in System health. Installation and organization IDs are 32 lowercase hexadecimal characters available in the console.

| Field | Meaning |
| --- | --- |
| organization_id, installation_id | Existing scoped IDs. Invalid ownership prevents startup |
| host, port, tls, ca_file | Broker host, port 8883 and TLS by default. Optional trusted CA path. Plain MQTT requires an explicit loopback IP and tls false |
| username, password | Dedicated broker credentials. Never copy the file into a support ticket |
| topic_prefix, cameras | Exact prefix without /events and a nonempty list of authorized camera names |
| mapping_revision | Positive integer, default 1. Advance when source interpretation changes |
| payload_bytes, queue_size, dedup_size | Defaults 65536, 256, 2048. Maximum 262144, 1024, 65536 respectively |

The grant is bound to the configured installation and a digest of nonsecret settings. A changed mapping needs a matching approval. Disable the previous source explicitly before replacing it. Omission stops ingestion but retains stored authorization for an identical configuration. Password rotation alone does not change the digest. Only projected person observations reach bounded in-memory deduplication and diagnostics. Phase 1 stores no raw events or crossing history. The separately enabled [Insights module](insights.md) adds commercial measurement history. Counters and gap information reset on adapter recreation. Observe failures, rejected messages, drops, disconnections, and the latest receipt. Reconnect delay grows to 60 seconds. Stop waits up to three seconds for adapter threads.

## API and limits

All routes are under /api/v1. Use application/json, the exact configured Origin for writes, and the Secure, HttpOnly, SameSite Strict host-only session cookie. Send the csrf value from the session as X-CSRF-Token on authenticated writes. Send a fresh UUID Idempotency-Key for each administrative change. Reuse it only to retry an identical command. No key is needed for authentication or logout.

| Method and path | Contract |
| --- | --- |
| GET /status | Initial enrollment flag only |
| POST /setup, POST /login | Token, name, username, password for setup. Organization ID, username, password for login. Both return current session context |
| GET /me, POST /logout | Current grants and defaults, or revoke the session with an empty JSON object |
| GET /health, POST /integration | Scoped diagnostics, or owner change with boolean enabled |
| PATCH /organization | Name, timezone, currency, and current version |
| GET /{collection} | Businesses, branches, installations, registers, users, or audit using lowercase names. Follow next_cursor with cursor and limit (1 to 100, default 50) |
| POST /{resource} | Same collections except audit. Name and parent ID for hierarchy. Username, password, role and branch_id for staff |
| PATCH /{resource}/{id} | Name and version, or role, branch_id, active, version and optional replacement password for staff |

Stale versions and conflicting receipts return 409. Administrative receipts expire opportunistically after 24 hours. Retry receipts return the original result except integration, which reconciles the current desired state. The ledger guarantees in [contracts](contracts.md) concern future economic operations. Do not use administrative receipts as a financial ledger.

The process accepts 32 concurrent connections, an 8 KiB JSON request limit, a five-second keep-alive, and a ten-second graceful request shutdown budget. Anonymous password work is capped at two concurrent operations, auth_per_minute attempts per process (default 30) and 10 attempts per account. A signed device cookie, set after a successful sign-in and valid for 180 days, moves that browser to a separate lane with its own limit, so an anonymous flood does not lock out known devices or open sessions. The cookie never replaces the password and names no account. New devices can still be refused during a flood. Set upstream client-level limits as well. Sessions expire after session_seconds (default 28800) and each account retains up to five sessions. Rotate secret to invalidate existing session digests. This also changes command fingerprints. Resolve in-flight retries before rotation.

At min_free_mb (default 256) the application guards new writes below the reserve. Logout and observer shutdown remain eligible if storage still permits a transaction. The reserve is not a physical quota. Use an isolated volume and monitor growth. Audit rows are append-only without automatic expiration. Set an approved retention, archive, and disposal policy before real deployments. Logs report route templates, status, and latency without request bodies. Protect logs and backup copies.

## Recovery and disablement

Run these commands from the repository root in the dedicated environment. Choose unused destination paths in existing protected directories.

```powershell
& $python -m commercial.db backup D:\CommerceData\store.db D:\Backups\snapshot.db
& $python -m commercial.db restore D:\Backups\snapshot.db D:\Recovery\recovered.db
& $python -m commercial.admin reset-owner D:\Recovery\recovered.db ORGANIZATION_ID OWNER_USERNAME
```

Backup uses a consistent SQLite snapshot. Restore validates identity, schema, integrity, and foreign keys, revokes sessions and disables observer grants. It preserves existing command receipts. With schema 003 it also closes active enrollments and revokes all customer credentials. Follow the [customer recovery procedure](customers.md#disable-restore-or-roll-back). Reset-owner is optional, requires trusted local access, and prompts privately twice. Stop commerce before credential recovery or changing databases.

Keep the old database intact. Reconcile writes after the snapshot, permissions and revoked credentials, verify the restored copy offline, change the private database path, and restart with the compatible version. Reauthorize the observer only after validation. No automatic downgrade or merge is supported. To disable the entire feature, stop only this process and preserve its data. Frigate requires no rollback.
