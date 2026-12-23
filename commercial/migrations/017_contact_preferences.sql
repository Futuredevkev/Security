CREATE TABLE customer_contact_verification (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    destination_type TEXT NOT NULL CHECK(destination_type IN ('phone','email')),
    destination_version INTEGER NOT NULL CHECK(destination_version > 0),
    key_id TEXT NOT NULL,
    dest_hmac TEXT NOT NULL CHECK(length(dest_hmac) = 64),
    method TEXT NOT NULL CHECK(method IN ('email','sms','whatsapp')),
    verified_ts INTEGER NOT NULL,
    revalidation_required INTEGER NOT NULL DEFAULT 0 CHECK(revalidation_required IN (0,1)),
    revoked_ts INTEGER,
    revoked_reason TEXT CHECK(
        revoked_reason IS NULL
        OR revoked_reason IN ('destination_changed','profile_cleared','closure','recovery')
    ),
    updated_ts INTEGER NOT NULL,
    PRIMARY KEY(customer_id, destination_type),
    CHECK(
        (destination_type = 'email' AND method = 'email')
        OR (destination_type = 'phone' AND method IN ('sms','whatsapp'))
    ),
    CHECK((revoked_ts IS NULL) = (revoked_reason IS NULL)),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE
) STRICT;
CREATE INDEX contact_verification_scope
    ON customer_contact_verification(organization_id, branch_id, customer_id);
CREATE INDEX contact_verification_key
    ON customer_contact_verification(key_id);

CREATE TABLE customer_contact_challenge (
    id TEXT NOT NULL PRIMARY KEY CHECK(length(id) = 32),
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    destination_type TEXT NOT NULL CHECK(destination_type IN ('phone','email')),
    destination_version INTEGER NOT NULL CHECK(destination_version > 0),
    delivery_channel TEXT NOT NULL CHECK(delivery_channel IN ('email','sms','whatsapp')),
    key_id TEXT NOT NULL,
    dest_hmac TEXT NOT NULL CHECK(length(dest_hmac) = 64),
    code_hmac TEXT NOT NULL CHECK(length(code_hmac) = 64),
    session_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'pending','verified','expired','locked','superseded','cancelled'
    )),
    dispatch_state TEXT NOT NULL CHECK(dispatch_state IN (
        'pending','dispatched','unconfigured','suppressed','failed'
    )),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0 AND attempts <= 5),
    created_ts INTEGER NOT NULL,
    expires_ts INTEGER NOT NULL,
    updated_ts INTEGER NOT NULL,
    CHECK(
        (destination_type = 'email' AND delivery_channel = 'email')
        OR (destination_type = 'phone' AND delivery_channel IN ('sms','whatsapp'))
    ),
    CHECK(expires_ts > created_ts),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE
) STRICT;
CREATE INDEX contact_challenge_customer
    ON customer_contact_challenge(organization_id, branch_id, customer_id, destination_type, created_ts);
CREATE INDEX contact_challenge_expires
    ON customer_contact_challenge(expires_ts);
CREATE INDEX contact_challenge_key
    ON customer_contact_challenge(key_id);

CREATE TABLE customer_contact_consent (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK(purpose IN (
        'award_available','award_reminder','final_rank_no_prize','promotional'
    )),
    channel TEXT NOT NULL CHECK(channel IN ('portal','email','sms','whatsapp','push')),
    granted INTEGER NOT NULL CHECK(granted IN (0,1)),
    notice_version TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    revalidation_required INTEGER NOT NULL DEFAULT 0 CHECK(revalidation_required IN (0,1)),
    source TEXT NOT NULL CHECK(source IN (
        'portal','staff_assisted_opt_out','provider_webhook','profile_clear','closure','recovery'
    )),
    updated_ts INTEGER NOT NULL,
    PRIMARY KEY(customer_id, purpose, channel),
    CHECK(purpose != 'promotional' OR granted = 0),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE
) STRICT;
CREATE INDEX contact_consent_scope
    ON customer_contact_consent(organization_id, branch_id, customer_id);

CREATE TABLE customer_contact_consent_event (
    seq INTEGER PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    purpose TEXT NOT NULL CHECK(purpose IN (
        'award_available','award_reminder','final_rank_no_prize','promotional'
    )),
    channel TEXT NOT NULL CHECK(channel IN ('portal','email','sms','whatsapp','push')),
    notice_version TEXT NOT NULL,
    consent_version INTEGER NOT NULL CHECK(consent_version > 0),
    action TEXT NOT NULL CHECK(action IN ('grant','revoke','opt_out','restore_flag')),
    decision INTEGER CHECK(decision IS NULL OR decision IN (0,1)),
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('titular','owner','staff','provider','system')),
    actor_id TEXT,
    source TEXT NOT NULL CHECK(source IN (
        'portal','staff_assisted_opt_out','provider_webhook','profile_clear','closure','recovery'
    )),
    reason TEXT NOT NULL CHECK(reason IN (
        'self_service','user_unsubscribe','customer_request',
        'sms_stop','whatsapp_stop','email_unsubscribe',
        'hard_bounce','spam_complaint','profile_cleared','closure','recovery'
    )),
    evidence_ref TEXT,
    CHECK((actor_kind IN ('owner','staff')) = (actor_id IS NOT NULL)),
    CHECK(purpose != 'promotional' OR decision IS NULL OR decision = 0),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, actor_id) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX contact_consent_event_customer
    ON customer_contact_consent_event(organization_id, branch_id, customer_id, seq);

CREATE TABLE customer_contact_suppression (
    id TEXT NOT NULL PRIMARY KEY CHECK(length(id) = 32),
    organization_id TEXT NOT NULL,
    branch_id TEXT,
    destination_type TEXT NOT NULL CHECK(destination_type IN ('phone','email')),
    channel TEXT NOT NULL CHECK(channel IN ('all','email','sms','whatsapp')),
    enc_version INTEGER NOT NULL DEFAULT 1 CHECK(enc_version = 1),
    key_id TEXT NOT NULL,
    dest_hmac TEXT NOT NULL CHECK(length(dest_hmac) = 64),
    nonce BLOB NOT NULL CHECK(length(nonce) = 12),
    ciphertext BLOB NOT NULL CHECK(length(ciphertext) >= 16),
    source TEXT NOT NULL CHECK(source IN (
        'titular_portal','owner_recorded_opt_out',
        'provider_opt_out','provider_hard_bounce','provider_complaint'
    )),
    reason TEXT NOT NULL CHECK(reason IN (
        'user_unsubscribe','customer_request',
        'sms_stop','whatsapp_stop','email_unsubscribe',
        'hard_bounce','spam_complaint'
    )),
    provider_ref TEXT,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    created_ts INTEGER NOT NULL,
    updated_ts INTEGER NOT NULL,
    lifted_ts INTEGER,
    lifted_by_actor_kind TEXT CHECK(
        lifted_by_actor_kind IS NULL OR lifted_by_actor_kind IN ('titular','system')
    ),
    CHECK(
        (destination_type = 'email' AND channel IN ('all','email'))
        OR (destination_type = 'phone' AND channel IN ('all','sms','whatsapp'))
    ),
    CHECK(
        (active = 1 AND lifted_ts IS NULL AND lifted_by_actor_kind IS NULL)
        OR (active = 0 AND lifted_ts IS NOT NULL AND lifted_by_actor_kind IS NOT NULL)
    ),
    FOREIGN KEY(organization_id) REFERENCES organizations(id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, branch_id) REFERENCES branches(organization_id, id)
) STRICT;
CREATE INDEX contact_suppression_lookup
    ON customer_contact_suppression(organization_id, destination_type, dest_hmac, active);
CREATE INDEX contact_suppression_key
    ON customer_contact_suppression(key_id);

CREATE TABLE customer_contact_event (
    seq INTEGER PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    destination_type TEXT CHECK(destination_type IS NULL OR destination_type IN ('phone','email')),
    destination_version INTEGER CHECK(destination_version IS NULL OR destination_version >= 0),
    channel TEXT CHECK(channel IS NULL OR channel IN ('portal','email','sms','whatsapp','push','all')),
    action TEXT NOT NULL CHECK(action IN (
        'verify_requested','verify_confirmed','verify_failed','verify_locked',
        'verification_invalidated','opt_out_recorded','suppression_lifted',
        'purge_clear','purge_close','restore_flag','key_rotate'
    )),
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('titular','owner','staff','provider','system')),
    actor_id TEXT,
    reason TEXT,
    evidence_ref TEXT,
    CHECK((actor_kind IN ('owner','staff')) = (actor_id IS NOT NULL)),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, actor_id) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX contact_event_customer
    ON customer_contact_event(organization_id, branch_id, customer_id, seq);
