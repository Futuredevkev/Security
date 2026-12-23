CREATE TABLE campaign_award_voucher (
    id TEXT PRIMARY KEY CHECK(length(id) = 32),
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    award_id TEXT NOT NULL,
    code_hash TEXT NOT NULL UNIQUE CHECK(length(code_hash) = 64),
    state TEXT NOT NULL CHECK(state IN ('active', 'redeemed', 'revoked', 'expired')),
    evidence_ref TEXT NOT NULL CHECK(evidence_ref IN (
        'in_person_verified', 'written_request', 'portal_support_ticket'
    )),
    issued_by TEXT NOT NULL,
    issued_ts INTEGER NOT NULL,
    expires_ts INTEGER NOT NULL,
    revoked_by TEXT,
    revoked_ts INTEGER,
    revoked_reason TEXT,
    redeemed_by TEXT,
    redeemed_ts INTEGER,
    CHECK(expires_ts > issued_ts),
    CHECK((state = 'revoked') = (revoked_ts IS NOT NULL)),
    CHECK((state = 'redeemed') = (redeemed_ts IS NOT NULL)),
    FOREIGN KEY(organization_id, branch_id) REFERENCES branches(organization_id, id),
    FOREIGN KEY(campaign_id) REFERENCES campaign(id),
    FOREIGN KEY(award_id) REFERENCES campaign_award(id),
    FOREIGN KEY(organization_id, issued_by) REFERENCES users(organization_id, id),
    FOREIGN KEY(organization_id, revoked_by) REFERENCES users(organization_id, id),
    FOREIGN KEY(organization_id, redeemed_by) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX campaign_award_voucher_award
    ON campaign_award_voucher(award_id, state, expires_ts);
CREATE UNIQUE INDEX campaign_award_voucher_one_active
    ON campaign_award_voucher(award_id)
    WHERE state = 'active';
