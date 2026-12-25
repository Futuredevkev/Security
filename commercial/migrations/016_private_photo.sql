CREATE TABLE customer_private_photo (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL PRIMARY KEY,
    photo_id TEXT NOT NULL UNIQUE,
    enc_version INTEGER NOT NULL DEFAULT 1 CHECK(enc_version = 1),
    key_id TEXT NOT NULL,
    nonce BLOB NOT NULL CHECK(length(nonce) = 12),
    content_type TEXT NOT NULL CHECK(content_type IN ('image/webp','image/jpeg')),
    width INTEGER NOT NULL CHECK(width BETWEEN 16 AND 320),
    height INTEGER NOT NULL CHECK(height BETWEEN 16 AND 320),
    byte_size INTEGER NOT NULL CHECK(byte_size > 0 AND byte_size <= 131072),
    sha256 TEXT NOT NULL CHECK(length(sha256) = 64),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    revalidation_required INTEGER NOT NULL DEFAULT 0 CHECK(revalidation_required IN (0,1)),
    assisted_pending INTEGER NOT NULL DEFAULT 0 CHECK(assisted_pending IN (0,1)),
    created_ts INTEGER NOT NULL,
    updated_ts INTEGER NOT NULL,
    created_by TEXT,
    updated_by TEXT,
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, created_by) REFERENCES users(organization_id, id),
    FOREIGN KEY(organization_id, updated_by) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX private_photo_scope ON customer_private_photo(organization_id, branch_id, customer_id);
CREATE INDEX private_photo_key ON customer_private_photo(key_id);

CREATE TABLE customer_private_photo_grant (
    token_hash TEXT NOT NULL PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('titular','owner')),
    actor_id TEXT,
    session_hash TEXT NOT NULL,
    expected_version INTEGER NOT NULL CHECK(expected_version >= 0),
    evidence_ref TEXT,
    created_ts INTEGER NOT NULL,
    expires_ts INTEGER NOT NULL,
    CHECK((actor_kind = 'owner') = (actor_id IS NOT NULL)),
    CHECK((actor_kind = 'owner') = (evidence_ref IS NOT NULL)),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, actor_id) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX private_photo_grant_customer ON customer_private_photo_grant(customer_id);
CREATE INDEX private_photo_grant_expires ON customer_private_photo_grant(expires_ts);

CREATE TABLE customer_private_photo_event (
    seq INTEGER PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    photo_id TEXT,
    ts INTEGER NOT NULL,
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('titular','owner','staff','system')),
    actor_id TEXT,
    action TEXT NOT NULL CHECK(action IN (
        'upload','replace','assisted_upload','assisted_replace',
        'read','delete','purge_close','restore_flag','revalidate','key_rotate'
    )),
    purpose TEXT NOT NULL CHECK(purpose IN (
        'self_service','award_contact','customer_request',
        'closure','recovery','maintenance'
    )),
    evidence_ref TEXT,
    CHECK((actor_kind IN ('owner','staff')) = (actor_id IS NOT NULL)),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, actor_id) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX private_photo_event_customer ON customer_private_photo_event(organization_id, branch_id, customer_id, seq);
CREATE INDEX private_photo_event_rate ON customer_private_photo_event(organization_id, branch_id, customer_id, action, ts);
