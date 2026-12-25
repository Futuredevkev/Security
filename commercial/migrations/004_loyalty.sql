CREATE TABLE loyalty_scope (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    host_branch_id TEXT NOT NULL,
    PRIMARY KEY(organization_id,branch_id),
    UNIQUE(organization_id,branch_id,host_branch_id),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id),
    FOREIGN KEY(organization_id,host_branch_id) REFERENCES branches(organization_id,id)
) STRICT;
CREATE TABLE loyalty_program (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version>0),
    currency TEXT NOT NULL,
    timezone TEXT NOT NULL,
    config TEXT NOT NULL,
    start INTEGER NOT NULL,
    draft INTEGER NOT NULL CHECK(draft IN (0,1)),
    actor_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    operation_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY(organization_id,branch_id,version),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id),
    FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id)
) STRICT;
CREATE TABLE loyalty_member (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    id TEXT PRIMARY KEY,
    referrer_id TEXT,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    balance INTEGER NOT NULL DEFAULT 0,
    tier TEXT,
    spend INTEGER NOT NULL DEFAULT 0 CHECK(spend>=0),
    purchases INTEGER NOT NULL DEFAULT 0 CHECK(purchases>=0),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version>0),
    UNIQUE(organization_id,branch_id,id),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id),
    FOREIGN KEY(organization_id,branch_id,referrer_id) REFERENCES loyalty_member(organization_id,branch_id,id)
) STRICT;
CREATE TABLE loyalty_link (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    host_branch_id TEXT NOT NULL,
    customer_id TEXT PRIMARY KEY,
    birthday_month INTEGER CHECK(birthday_month BETWEEN 1 AND 12),
    member_id TEXT NOT NULL,
    segmentation INTEGER NOT NULL CHECK(segmentation IN (0,1)),
    UNIQUE(organization_id,branch_id,member_id),
    FOREIGN KEY(organization_id,branch_id,host_branch_id) REFERENCES loyalty_scope(organization_id,branch_id,host_branch_id),
    FOREIGN KEY(organization_id,host_branch_id,member_id) REFERENCES loyalty_member(organization_id,branch_id,id),
    FOREIGN KEY(organization_id,branch_id,customer_id) REFERENCES customer(organization_id,branch_id,id) ON DELETE CASCADE
) STRICT;
CREATE INDEX loyalty_links ON loyalty_link(member_id);
CREATE TRIGGER loyalty_unlink AFTER UPDATE OF active ON customer WHEN NEW.active=0
BEGIN
    DELETE FROM loyalty_link WHERE customer_id=NEW.id;
END;
CREATE TRIGGER loyalty_disable AFTER DELETE ON loyalty_link
WHEN NOT EXISTS(SELECT 1 FROM loyalty_link WHERE member_id=OLD.member_id)
BEGIN
    UPDATE loyalty_member SET active=0,version=version+1 WHERE id=OLD.member_id;
END;
CREATE TABLE loyalty_consent (
    seq INTEGER PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    host_branch_id TEXT NOT NULL,
    member_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    actor_id TEXT,
    action TEXT NOT NULL,
    segmentation INTEGER NOT NULL CHECK(segmentation IN (0,1)),
    operation_id TEXT NOT NULL,
    FOREIGN KEY(organization_id,branch_id,host_branch_id) REFERENCES loyalty_scope(organization_id,branch_id,host_branch_id),
    FOREIGN KEY(organization_id,host_branch_id,member_id) REFERENCES loyalty_member(organization_id,branch_id,id),
    FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id)
) STRICT;
CREATE TABLE loyalty_movement (
    seq INTEGER PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    host_branch_id TEXT NOT NULL,
    member_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('purchase','refund','adjustment','redemption','reversal','expiry','referral','visit','close')),
    points INTEGER NOT NULL,
    ts INTEGER NOT NULL,
    actor_id TEXT,
    source_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    detail TEXT NOT NULL,
    local_seq INTEGER NOT NULL CHECK(local_seq>0),
    UNIQUE(member_id,operation_id,kind,source_id),
    FOREIGN KEY(organization_id,branch_id,host_branch_id) REFERENCES loyalty_scope(organization_id,branch_id,host_branch_id),
    FOREIGN KEY(organization_id,host_branch_id,member_id) REFERENCES loyalty_member(organization_id,branch_id,id),
    FOREIGN KEY(organization_id,host_branch_id,version) REFERENCES loyalty_program(organization_id,branch_id,version),
    FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id)
) STRICT;
CREATE INDEX loyalty_history ON loyalty_movement(member_id,seq);
CREATE INDEX loyalty_by_branch ON loyalty_movement(organization_id,branch_id,ts);
CREATE UNIQUE INDEX loyalty_award_once ON loyalty_movement(member_id,kind,source_id)
    WHERE kind IN ('purchase','visit','referral','reversal','expiry');
CREATE TRIGGER loyalty_no_update BEFORE UPDATE ON loyalty_movement
BEGIN
    SELECT RAISE(ABORT,'Immutable movement');
END;
CREATE TRIGGER loyalty_no_delete BEFORE DELETE ON loyalty_movement
BEGIN
    SELECT RAISE(ABORT,'Immutable movement');
END;
CREATE TRIGGER loyalty_rule_no_update BEFORE UPDATE ON loyalty_program
BEGIN
    SELECT RAISE(ABORT,'Immutable rules');
END;
CREATE TRIGGER loyalty_rule_no_delete BEFORE DELETE ON loyalty_program
BEGIN
    SELECT RAISE(ABORT,'Immutable rules');
END;
CREATE TABLE loyalty_lot (
    seq INTEGER PRIMARY KEY REFERENCES loyalty_movement(seq),
    member_id TEXT NOT NULL REFERENCES loyalty_member(id),
    remaining INTEGER NOT NULL CHECK(remaining>=0),
    expired INTEGER NOT NULL DEFAULT 0 CHECK(expired>=0),
    expires INTEGER NOT NULL
) STRICT;
CREATE INDEX loyalty_first_expiry ON loyalty_lot(member_id,expires,seq) WHERE remaining>0;
CREATE TABLE loyalty_purchase (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    host_branch_id TEXT NOT NULL,
    member_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    seq INTEGER NOT NULL REFERENCES loyalty_movement(seq),
    referral_seq INTEGER REFERENCES loyalty_movement(seq),
    amount INTEGER NOT NULL CHECK(amount>0),
    returned INTEGER NOT NULL DEFAULT 0 CHECK(returned>=0 AND returned<=amount),
    revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked>=0),
    FOREIGN KEY(organization_id,branch_id,host_branch_id) REFERENCES loyalty_scope(organization_id,branch_id,host_branch_id),
    FOREIGN KEY(organization_id,host_branch_id,member_id) REFERENCES loyalty_member(organization_id,branch_id,id)
) STRICT;
CREATE INDEX loyalty_tier_window ON loyalty_purchase(member_id,ts,amount,returned);
CREATE TABLE loyalty_tier (
    seq INTEGER PRIMARY KEY,
    member_id TEXT NOT NULL REFERENCES loyalty_member(id),
    ts INTEGER NOT NULL,
    version INTEGER NOT NULL,
    tier TEXT,
    operation_id TEXT NOT NULL
) STRICT;
CREATE INDEX loyalty_tier_history ON loyalty_tier(member_id,seq);
CREATE TABLE loyalty_redemption (
    id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    host_branch_id TEXT NOT NULL,
    member_id TEXT NOT NULL,
    reward_id TEXT NOT NULL,
    name TEXT NOT NULL,
    cost INTEGER NOT NULL CHECK(cost>0),
    kind TEXT NOT NULL,
    ts INTEGER NOT NULL,
    coupon_id TEXT UNIQUE,
    expires INTEGER,
    used TEXT UNIQUE,
    reversed TEXT UNIQUE,
    CHECK(used IS NULL OR reversed IS NULL),
    CHECK((coupon_id IS NULL)=(expires IS NULL)),
    FOREIGN KEY(organization_id,branch_id,host_branch_id) REFERENCES loyalty_scope(organization_id,branch_id,host_branch_id),
    FOREIGN KEY(organization_id,host_branch_id,member_id) REFERENCES loyalty_member(organization_id,branch_id,id)
) STRICT;
CREATE INDEX loyalty_coupon_pending ON loyalty_redemption(member_id,branch_id,expires) WHERE used IS NULL AND reversed IS NULL;
CREATE TABLE loyalty_inventory (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    reward_id TEXT NOT NULL,
    claimed INTEGER NOT NULL CHECK(claimed>=0),
    PRIMARY KEY(organization_id,branch_id,reward_id),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id)
) STRICT;

CREATE INDEX loyalty_lot_member ON loyalty_lot(member_id,remaining);
CREATE INDEX loyalty_stock_reconciliation ON loyalty_redemption(organization_id,host_branch_id,reward_id) WHERE reversed IS NULL;
CREATE INDEX loyalty_caps ON loyalty_movement(member_id,ts,points) WHERE kind='purchase';
CREATE INDEX loyalty_program_active ON loyalty_program(organization_id,branch_id,version,start) WHERE draft=0;
CREATE INDEX loyalty_latest_valid ON loyalty_purchase(member_id,ts) WHERE returned<amount;

CREATE UNIQUE INDEX loyalty_branch_history ON loyalty_movement(member_id,branch_id,local_seq);
CREATE TABLE loyalty_branch_totals (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    member_id TEXT NOT NULL REFERENCES loyalty_member(id),
    spend INTEGER NOT NULL CHECK(spend>=0),
    purchases INTEGER NOT NULL CHECK(purchases>=0),
    PRIMARY KEY(organization_id,branch_id,member_id),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id)
) STRICT;
CREATE TRIGGER loyalty_local_sale AFTER INSERT ON loyalty_purchase
BEGIN
    INSERT INTO loyalty_branch_totals VALUES(NEW.organization_id,NEW.branch_id,NEW.member_id,NEW.amount,1)
    ON CONFLICT DO UPDATE SET spend=spend+NEW.amount,purchases=purchases+1;
END;
CREATE TRIGGER loyalty_local_return AFTER UPDATE OF returned ON loyalty_purchase
BEGIN
    UPDATE loyalty_branch_totals SET spend=spend+OLD.returned-NEW.returned,
        purchases=purchases-(NEW.returned=NEW.amount)
        WHERE organization_id=NEW.organization_id AND branch_id=NEW.branch_id AND member_id=NEW.member_id;
END;

CREATE TABLE loyalty_allocation (
    debit INTEGER NOT NULL REFERENCES loyalty_movement(seq),
    lot INTEGER NOT NULL REFERENCES loyalty_lot(seq),
    points INTEGER NOT NULL CHECK(points>0),
    PRIMARY KEY(debit,lot)
) STRICT;
CREATE TRIGGER loyalty_alloc_keep BEFORE DELETE ON loyalty_allocation
BEGIN
    SELECT RAISE(ABORT,'Immutable allocation');
END;
CREATE TRIGGER loyalty_alloc_seal BEFORE UPDATE ON loyalty_allocation
BEGIN
    SELECT RAISE(ABORT,'Immutable allocation');
END;

CREATE TABLE loyalty_hold (
    seq INTEGER PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    actor_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    operation_id TEXT NOT NULL UNIQUE,
    FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id)
) STRICT;
CREATE INDEX loyalty_hold_scope ON loyalty_hold(organization_id,branch_id,seq);
CREATE TRIGGER loyalty_hold_keep BEFORE DELETE ON loyalty_hold
BEGIN
    SELECT RAISE(ABORT,'Immutable hold');
END;
CREATE TRIGGER loyalty_hold_seal BEFORE UPDATE ON loyalty_hold
BEGIN
    SELECT RAISE(ABORT,'Immutable hold');
END;
