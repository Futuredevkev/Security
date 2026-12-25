CREATE TABLE staff_notice (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    event TEXT NOT NULL,
    audience TEXT NOT NULL,
    subject TEXT NOT NULL,
    occurrence TEXT NOT NULL,
    reason TEXT NOT NULL,
    ts INTEGER NOT NULL,
    telegram TEXT NOT NULL CHECK(telegram IN
        ('off','queued','sending','sent','failed','uncertain','expired')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_ts INTEGER NOT NULL,
    UNIQUE(event,subject,occurrence,audience),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id)
) STRICT;
CREATE INDEX staff_notice_inbox ON staff_notice(organization_id,branch_id,ts DESC);
CREATE INDEX staff_notice_queue ON staff_notice(next_ts)
    WHERE telegram IN ('queued','sending');

CREATE TABLE staff_notice_read (
    notice_id TEXT NOT NULL REFERENCES staff_notice(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id),
    PRIMARY KEY(notice_id,user_id)
) STRICT;

-- Foreign keys that SQLite had to check with a full table scan
CREATE INDEX loyalty_link_customer ON loyalty_link(organization_id,branch_id,customer_id);
CREATE INDEX portal_code_customer ON portal_code(organization_id,branch_id,customer_id);
CREATE INDEX synthetic_template_customer
    ON synthetic_template(organization_id,branch_id,customer_id);
CREATE INDEX reward_notice_portal ON reward_notice(portal_notice_id);
CREATE INDEX reward_notice_person ON reward_notice(customer_id);
CREATE INDEX reward_manual_contact_notice ON reward_manual_contact(notice_id);
