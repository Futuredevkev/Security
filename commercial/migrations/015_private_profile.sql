CREATE TABLE customer_private_profile (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL PRIMARY KEY,
    profile_ref TEXT NOT NULL UNIQUE,
    enc_version INTEGER NOT NULL DEFAULT 1 CHECK(enc_version = 1),
    key_id TEXT NOT NULL,
    nonce BLOB NOT NULL CHECK(length(nonce) = 12),
    ciphertext BLOB NOT NULL CHECK(length(ciphertext) >= 16),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    phone_version INTEGER NOT NULL DEFAULT 0 CHECK(phone_version >= 0),
    email_version INTEGER NOT NULL DEFAULT 0 CHECK(email_version >= 0),
    has_phone INTEGER NOT NULL DEFAULT 0 CHECK(has_phone IN (0,1)),
    has_email INTEGER NOT NULL DEFAULT 0 CHECK(has_email IN (0,1)),
    whatsapp_available INTEGER NOT NULL DEFAULT 0 CHECK(whatsapp_available IN (0,1)),
    preferred_channel TEXT CHECK(
        preferred_channel IS NULL
        OR preferred_channel IN ('portal','email','sms','whatsapp','push','in_person')
    ),
    revalidation_required INTEGER NOT NULL DEFAULT 0 CHECK(revalidation_required IN (0,1)),
    assisted_pending INTEGER NOT NULL DEFAULT 0 CHECK(assisted_pending IN (0,1)),
    created_ts INTEGER NOT NULL,
    updated_ts INTEGER NOT NULL,
    created_by TEXT,
    updated_by TEXT,
    CHECK(has_phone = 1 OR whatsapp_available = 0),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, created_by) REFERENCES users(organization_id, id),
    FOREIGN KEY(organization_id, updated_by) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX private_profile_scope ON customer_private_profile(organization_id, branch_id, customer_id);
CREATE INDEX private_profile_key ON customer_private_profile(key_id);

CREATE TABLE customer_private_event (
    seq INTEGER PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    profile_ref TEXT,
    ts INTEGER NOT NULL,
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('titular','owner','staff','system')),
    actor_id TEXT,
    action TEXT NOT NULL CHECK(action IN (
        'create','update','assisted_create','assisted_update',
        'read','reveal_contact','copy_contact',
        'export','clear','purge_close','restore_flag','revalidate','key_rotate'
    )),
    purpose TEXT NOT NULL CHECK(purpose IN (
        'self_service','award_contact','customer_request',
        'rights_export','closure','recovery','maintenance'
    )),
    evidence_ref TEXT,
    fields_mask TEXT,
    CHECK((actor_kind IN ('owner','staff')) = (actor_id IS NOT NULL)),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, actor_id) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX private_event_customer ON customer_private_event(organization_id, branch_id, customer_id, seq);
