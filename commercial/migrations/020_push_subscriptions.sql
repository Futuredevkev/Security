CREATE TABLE customer_push_subscription (
    id TEXT NOT NULL PRIMARY KEY CHECK(length(id) = 32),
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    session_hash TEXT NOT NULL,
    enc_version INTEGER NOT NULL DEFAULT 1 CHECK(enc_version = 1),
    key_id TEXT NOT NULL,
    endpoint_hmac TEXT NOT NULL CHECK(length(endpoint_hmac) = 64),
    nonce BLOB NOT NULL CHECK(length(nonce) = 12),
    ciphertext BLOB NOT NULL CHECK(length(ciphertext) >= 16),
    device_label TEXT NOT NULL CHECK(length(device_label) BETWEEN 1 AND 64),
    state TEXT NOT NULL CHECK(state IN ('active','revoked','expired')),
    revalidation_required INTEGER NOT NULL DEFAULT 0 CHECK(revalidation_required IN (0,1)),
    created_ts INTEGER NOT NULL,
    updated_ts INTEGER NOT NULL,
    last_used_ts INTEGER,
    revoked_ts INTEGER,
    revoked_reason TEXT CHECK(
        revoked_reason IS NULL
        OR revoked_reason IN (
            'user_unlinked','logout','session_rotated','shared_device_reassigned',
            'endpoint_expired','opt_out','profile_cleared','closure','recovery',
            'account_recovery'
        )
    ),
    CHECK(
        (state = 'active' AND revoked_ts IS NULL AND revoked_reason IS NULL)
        OR (state != 'active' AND revoked_ts IS NOT NULL AND revoked_reason IS NOT NULL)
    ),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE
) STRICT;
CREATE INDEX push_sub_customer
    ON customer_push_subscription(organization_id, branch_id, customer_id, state, updated_ts DESC);
CREATE INDEX push_sub_session
    ON customer_push_subscription(customer_id, session_hash, state);
CREATE INDEX push_sub_endpoint
    ON customer_push_subscription(organization_id, endpoint_hmac, state);
CREATE INDEX push_sub_key
    ON customer_push_subscription(key_id);

CREATE TABLE customer_push_event (
    seq INTEGER PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    subscription_id TEXT NOT NULL CHECK(length(subscription_id) = 32),
    ts INTEGER NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'subscribed','relinked','unlinked','revoked_logout','revoked_shared_device',
        'revoked_session','expired_provider','revoked_opt_out','purge_clear',
        'purge_close','restore_revoked','key_rotate'
    )),
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('titular','owner','staff','provider','system')),
    actor_id TEXT,
    reason TEXT,
    CHECK((actor_kind IN ('owner','staff')) = (actor_id IS NOT NULL)),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, actor_id) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX push_event_customer
    ON customer_push_event(organization_id, branch_id, customer_id, seq DESC);
