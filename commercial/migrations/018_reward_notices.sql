CREATE TABLE reward_installation (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    installation_id TEXT NOT NULL CHECK(length(installation_id) = 32),
    created_ts INTEGER NOT NULL
) STRICT;

CREATE TABLE reward_dispatch_policy (
    organization_id TEXT PRIMARY KEY,
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    dispatcher_enabled INTEGER NOT NULL DEFAULT 0 CHECK(dispatcher_enabled IN (0,1)),
    paused INTEGER NOT NULL DEFAULT 1 CHECK(paused IN (0,1)),
    restore_frozen INTEGER NOT NULL DEFAULT 0 CHECK(restore_frozen IN (0,1)),
    rehearsal INTEGER NOT NULL DEFAULT 1 CHECK(rehearsal IN (0,1)),
    rehearsal_customers TEXT NOT NULL DEFAULT '[]',
    email_enabled INTEGER NOT NULL DEFAULT 0 CHECK(email_enabled IN (0,1)),
    sms_enabled INTEGER NOT NULL DEFAULT 0 CHECK(sms_enabled IN (0,1)),
    whatsapp_enabled INTEGER NOT NULL DEFAULT 0 CHECK(whatsapp_enabled IN (0,1)),
    push_enabled INTEGER NOT NULL DEFAULT 0 CHECK(push_enabled IN (0,1)),
    quiet_start_hour INTEGER NOT NULL DEFAULT 22 CHECK(quiet_start_hour BETWEEN 0 AND 23),
    quiet_end_hour INTEGER NOT NULL DEFAULT 8 CHECK(quiet_end_hour BETWEEN 0 AND 23),
    quiet_expiry_policy TEXT NOT NULL DEFAULT 'suppress_if_expired' CHECK(
        quiet_expiry_policy IN (
            'suppress_if_expired','send_before_expiry_window','defer_to_manual'
        )
    ),
    per_customer_daily_cap INTEGER NOT NULL DEFAULT 3 CHECK(
        per_customer_daily_cap BETWEEN 1 AND 20
    ),
    per_org_hourly_cap INTEGER NOT NULL DEFAULT 60 CHECK(
        per_org_hourly_cap BETWEEN 1 AND 1000
    ),
    reconnect_ramp_per_tick INTEGER NOT NULL DEFAULT 5 CHECK(
        reconnect_ramp_per_tick BETWEEN 1 AND 25
    ),
    attempt_retention_days INTEGER NOT NULL DEFAULT 90 CHECK(
        attempt_retention_days BETWEEN 7 AND 365
    ),
    updated_ts INTEGER NOT NULL,
    updated_by TEXT,
    FOREIGN KEY(organization_id) REFERENCES organizations(id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, updated_by) REFERENCES users(organization_id, id)
) STRICT;

CREATE TABLE reward_portal_notice (
    id TEXT PRIMARY KEY CHECK(length(id) = 32),
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    award_id TEXT,
    subject_key TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK(purpose IN (
        'award_available','award_reminder','final_rank_no_prize'
    )),
    occurrence INTEGER NOT NULL DEFAULT 1 CHECK(occurrence >= 1 AND occurrence <= 10),
    reward_id TEXT,
    expires_ts INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN (
        'active','dismissed','superseded','cancelled'
    )),
    created_ts INTEGER NOT NULL,
    read_ts INTEGER,
    updated_ts INTEGER NOT NULL,
    UNIQUE(subject_key, purpose, occurrence),
    CHECK(
        (purpose = 'final_rank_no_prize' AND award_id IS NULL)
        OR (purpose != 'final_rank_no_prize' AND award_id IS NOT NULL)
    ),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE,
    FOREIGN KEY(campaign_id) REFERENCES campaign(id),
    FOREIGN KEY(award_id) REFERENCES campaign_award(id)
) STRICT;
CREATE INDEX reward_portal_inbox
    ON reward_portal_notice(organization_id, branch_id, customer_id, created_ts DESC);
CREATE INDEX reward_portal_unread
    ON reward_portal_notice(organization_id, branch_id, customer_id, status, read_ts);
CREATE INDEX reward_portal_award
    ON reward_portal_notice(award_id);

CREATE TABLE reward_notice (
    id TEXT PRIMARY KEY CHECK(length(id) = 32),
    installation_id TEXT NOT NULL CHECK(length(installation_id) = 32),
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    award_id TEXT,
    subject_key TEXT NOT NULL,
    member_id TEXT NOT NULL,
    customer_id TEXT,
    purpose TEXT NOT NULL CHECK(purpose IN (
        'award_available','award_reminder','final_rank_no_prize'
    )),
    occurrence INTEGER NOT NULL DEFAULT 1 CHECK(occurrence >= 1 AND occurrence <= 10),
    notice_mode TEXT NOT NULL CHECK(notice_mode IN ('local_only','manual','automatic')),
    delivery_strategy TEXT NOT NULL CHECK(delivery_strategy IN (
        'preferred_with_fallback','all_authorized_channels'
    )),
    state TEXT NOT NULL CHECK(state IN (
        'portal_only','pending_review','queued','sending',
        'provider_accepted','delivery_confirmed','transient_failed',
        'permanent_rejected','unknown_outcome','suppressed','cancelled','expired'
    )),
    portal_notice_id TEXT,
    reason TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    expires_ts INTEGER NOT NULL,
    approved_by TEXT,
    approved_ts INTEGER,
    created_ts INTEGER NOT NULL,
    updated_ts INTEGER NOT NULL,
    UNIQUE(installation_id, subject_key, purpose, occurrence),
    CHECK(
        (purpose = 'final_rank_no_prize' AND award_id IS NULL)
        OR (purpose != 'final_rank_no_prize' AND award_id IS NOT NULL)
    ),
    FOREIGN KEY(organization_id, branch_id) REFERENCES branches(organization_id, id),
    FOREIGN KEY(campaign_id) REFERENCES campaign(id),
    FOREIGN KEY(award_id) REFERENCES campaign_award(id),
    FOREIGN KEY(member_id) REFERENCES loyalty_member(id),
    FOREIGN KEY(customer_id) REFERENCES customer(id) ON DELETE SET NULL,
    FOREIGN KEY(portal_notice_id) REFERENCES reward_portal_notice(id) ON DELETE SET NULL,
    FOREIGN KEY(organization_id, approved_by) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX reward_notice_branch
    ON reward_notice(organization_id, branch_id, updated_ts DESC);
CREATE INDEX reward_notice_campaign
    ON reward_notice(campaign_id, state);
CREATE INDEX reward_notice_award
    ON reward_notice(award_id, occurrence DESC);
CREATE INDEX reward_notice_customer
    ON reward_notice(organization_id, branch_id, customer_id, state);

CREATE TABLE reward_notice_dispatch (
    id TEXT PRIMARY KEY CHECK(length(id) = 32),
    notice_id TEXT NOT NULL,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    channel TEXT NOT NULL CHECK(channel IN ('email','sms','whatsapp','push')),
    priority INTEGER NOT NULL DEFAULT 0 CHECK(priority >= 0 AND priority <= 10),
    idempotency_key TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL CHECK(state IN (
        'pending_review','queued','sending','provider_accepted',
        'delivery_confirmed','transient_failed','permanent_rejected',
        'unknown_outcome','suppressed','cancelled','expired'
    )),
    destination_version INTEGER NOT NULL DEFAULT 0 CHECK(destination_version >= 0),
    consent_version INTEGER NOT NULL DEFAULT 0 CHECK(consent_version >= 0),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0 AND attempt_count <= 20),
    max_attempts INTEGER NOT NULL DEFAULT 5 CHECK(max_attempts >= 1 AND max_attempts <= 20),
    next_attempt_ts INTEGER NOT NULL DEFAULT 0,
    lease_owner TEXT,
    lease_expires_ts INTEGER,
    provider_name TEXT,
    provider_ref TEXT,
    rehearsal INTEGER NOT NULL DEFAULT 1 CHECK(rehearsal IN (0,1)),
    last_reason TEXT,
    last_attempt_ts INTEGER,
    accepted_ts INTEGER,
    confirmed_ts INTEGER,
    created_ts INTEGER NOT NULL,
    updated_ts INTEGER NOT NULL,
    UNIQUE(notice_id, channel),
    CHECK(
        (state = 'sending' AND lease_owner IS NOT NULL AND lease_expires_ts IS NOT NULL)
        OR (state != 'sending' AND lease_owner IS NULL AND lease_expires_ts IS NULL)
    ),
    FOREIGN KEY(notice_id) REFERENCES reward_notice(id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, branch_id) REFERENCES branches(organization_id, id)
) STRICT;
CREATE INDEX reward_dispatch_due
    ON reward_notice_dispatch(state, next_attempt_ts, organization_id);
CREATE INDEX reward_dispatch_lease
    ON reward_notice_dispatch(state, lease_expires_ts);
CREATE INDEX reward_dispatch_notice
    ON reward_notice_dispatch(notice_id, state);
CREATE INDEX reward_dispatch_provider_ref
    ON reward_notice_dispatch(organization_id, provider_name, provider_ref)
    WHERE provider_ref IS NOT NULL;

CREATE TABLE reward_notice_attempt (
    id TEXT PRIMARY KEY CHECK(length(id) = 32),
    dispatch_id TEXT NOT NULL,
    notice_id TEXT NOT NULL,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    channel TEXT NOT NULL CHECK(channel IN ('email','sms','whatsapp','push')),
    attempt_no INTEGER NOT NULL CHECK(attempt_no >= 1),
    destination_version INTEGER NOT NULL DEFAULT 0 CHECK(destination_version >= 0),
    consent_version INTEGER NOT NULL DEFAULT 0 CHECK(consent_version >= 0),
    idempotency_key TEXT NOT NULL,
    provider_name TEXT NOT NULL,
    rehearsal INTEGER NOT NULL CHECK(rehearsal IN (0,1)),
    outcome TEXT NOT NULL CHECK(outcome IN (
        'provider_accepted','delivery_confirmed','transient_failed',
        'permanent_rejected','unknown_outcome','suppressed','cancelled','expired'
    )),
    reason TEXT,
    provider_ref TEXT,
    http_status INTEGER,
    latency_ms INTEGER NOT NULL DEFAULT 0 CHECK(latency_ms >= 0),
    started_ts INTEGER NOT NULL,
    finished_ts INTEGER NOT NULL,
    UNIQUE(dispatch_id, attempt_no),
    FOREIGN KEY(dispatch_id) REFERENCES reward_notice_dispatch(id) ON DELETE CASCADE,
    FOREIGN KEY(notice_id) REFERENCES reward_notice(id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, branch_id) REFERENCES branches(organization_id, id)
) STRICT;
CREATE INDEX reward_attempt_org_ts
    ON reward_notice_attempt(organization_id, finished_ts DESC);
CREATE INDEX reward_attempt_notice
    ON reward_notice_attempt(notice_id, finished_ts DESC);

CREATE TABLE reward_notice_event (
    seq INTEGER PRIMARY KEY,
    notice_id TEXT NOT NULL,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('system','owner','titular','provider')),
    actor_id TEXT,
    action TEXT NOT NULL CHECK(action IN (
        'created','approved','queued','claimed','lease_recovered',
        'provider_accepted','delivery_confirmed','transient_failed',
        'permanent_rejected','fallback_queued','unknown_outcome',
        'reconciled','suppressed','cancelled','expired',
        'resend_requested','portal_read','restore_frozen',
        'duplicate_avoided','callback_ignored'
    )),
    channel TEXT CHECK(channel IS NULL OR channel IN (
        'portal','email','sms','whatsapp','push'
    )),
    reason TEXT,
    CHECK((actor_kind = 'owner') = (actor_id IS NOT NULL)),
    FOREIGN KEY(notice_id) REFERENCES reward_notice(id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id, branch_id) REFERENCES branches(organization_id, id),
    FOREIGN KEY(organization_id, actor_id) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX reward_notice_event_notice
    ON reward_notice_event(notice_id, seq DESC);
CREATE INDEX reward_notice_event_org_ts
    ON reward_notice_event(organization_id, ts DESC);

CREATE TABLE reward_manual_contact (
    id TEXT PRIMARY KEY CHECK(length(id) = 32),
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    award_id TEXT NOT NULL,
    notice_id TEXT,
    actor_id TEXT NOT NULL,
    channel TEXT NOT NULL CHECK(channel IN ('in_person','phone_call','external_app')),
    outcome TEXT NOT NULL CHECK(outcome IN (
        'reached','left_message','no_answer','wrong_contact','declined','delivered_guidance'
    )),
    next_step TEXT NOT NULL CHECK(next_step IN (
        'await_pickup','retry_later','verify_in_person','record_opt_out','closed'
    )),
    external_data_exit_acknowledged INTEGER NOT NULL DEFAULT 0 CHECK(
        external_data_exit_acknowledged IN (0,1)
    ),
    ts INTEGER NOT NULL,
    CHECK(
        channel = 'in_person' OR external_data_exit_acknowledged = 1
    ),
    FOREIGN KEY(organization_id, branch_id, customer_id)
        REFERENCES customer(organization_id, branch_id, id) ON DELETE CASCADE,
    FOREIGN KEY(campaign_id) REFERENCES campaign(id),
    FOREIGN KEY(award_id) REFERENCES campaign_award(id),
    FOREIGN KEY(notice_id) REFERENCES reward_notice(id) ON DELETE SET NULL,
    FOREIGN KEY(organization_id, actor_id) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX reward_manual_contact_award
    ON reward_manual_contact(award_id, ts DESC);
CREATE INDEX reward_manual_contact_customer
    ON reward_manual_contact(organization_id, branch_id, customer_id, ts DESC);
