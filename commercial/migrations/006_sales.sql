CREATE TABLE sales_freeze (
    organization_id TEXT PRIMARY KEY REFERENCES organizations(id)
) STRICT;

CREATE TABLE sales_assignment (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    PRIMARY KEY(organization_id,branch_id,actor_id),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id),
    FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id)
) STRICT;
CREATE TRIGGER sales_revoke AFTER UPDATE ON users
BEGIN
    DELETE FROM sales_assignment WHERE actor_id=NEW.id;
END;

CREATE TABLE sales_shift (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    register_id TEXT NOT NULL,
    id TEXT PRIMARY KEY,
    actor_id TEXT NOT NULL,
    opened INTEGER NOT NULL,
    currency TEXT NOT NULL,
    timezone TEXT NOT NULL,
    opening INTEGER NOT NULL CHECK(opening>=0),
    expected INTEGER NOT NULL CHECK(expected>=0),
    closed INTEGER,
    declared INTEGER,
    UNIQUE(organization_id,branch_id,register_id,id),
    FOREIGN KEY(organization_id,branch_id,register_id) REFERENCES registers(organization_id,branch_id,id),
    FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id)
) STRICT;
CREATE UNIQUE INDEX sales_active ON sales_shift(register_id) WHERE closed IS NULL;
CREATE UNIQUE INDEX sales_operator ON sales_shift(actor_id) WHERE closed IS NULL;
CREATE INDEX sales_shifts ON sales_shift(organization_id,branch_id,opened);

CREATE TABLE sales_entry (
    seq INTEGER NOT NULL,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    id TEXT NOT NULL UNIQUE,
    register_id TEXT,
    actor_id TEXT NOT NULL,
    shift_id TEXT,
    action TEXT NOT NULL,
    ts INTEGER NOT NULL,
    day TEXT NOT NULL,
    timezone TEXT NOT NULL,
    currency TEXT NOT NULL,
    member_id TEXT,
    amount INTEGER NOT NULL,
    refunded INTEGER NOT NULL DEFAULT 0 CHECK(refunded=0 OR refunded BETWEEN 1 AND amount),
    cash INTEGER NOT NULL DEFAULT 0,
    payments TEXT NOT NULL,
    items TEXT NOT NULL,
    reference TEXT,
    target TEXT,
    reason TEXT,
    UNIQUE(organization_id,branch_id,id),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id),
    FOREIGN KEY(organization_id,branch_id,register_id) REFERENCES registers(organization_id,branch_id,id),
    FOREIGN KEY(organization_id,branch_id,register_id,shift_id) REFERENCES sales_shift(organization_id,branch_id,register_id,id),
    FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id)
) STRICT;
CREATE UNIQUE INDEX sales_receipt ON sales_entry(organization_id,branch_id,register_id,reference) WHERE reference IS NOT NULL;
CREATE UNIQUE INDEX sales_log ON sales_entry(organization_id,branch_id,seq);
CREATE INDEX sales_counter ON sales_entry(organization_id,branch_id,register_id,actor_id,seq);
CREATE INDEX sales_similar ON sales_entry(register_id,action,amount,ts);
CREATE INDEX sales_by_member ON sales_entry(organization_id,branch_id,member_id,seq);
CREATE INDEX sales_related ON sales_entry(organization_id,branch_id,target);
CREATE INDEX sales_till ON sales_entry(shift_id);
CREATE TRIGGER sales_keep BEFORE DELETE ON sales_entry
BEGIN
    SELECT RAISE(ABORT,'Retain economic history');
END;
CREATE TRIGGER sales_seal BEFORE UPDATE OF seq,organization_id,branch_id,id,register_id,actor_id,shift_id,action,ts,day,timezone,currency,member_id,amount,cash,payments,items,reference,target,reason ON sales_entry
BEGIN
    SELECT RAISE(ABORT,'Immutable operation');
END;

CREATE TABLE sales_receipt_key (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    key TEXT NOT NULL,
    operation_id TEXT NOT NULL UNIQUE,
    fingerprint TEXT NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY(organization_id,key),
    FOREIGN KEY(organization_id,branch_id,operation_id) REFERENCES sales_entry(organization_id,branch_id,id)
) STRICT;
CREATE TRIGGER sales_keep_key BEFORE DELETE ON sales_receipt_key
BEGIN
    SELECT RAISE(ABORT,'Retain economic receipts');
END;
CREATE TRIGGER sales_seal_key BEFORE UPDATE ON sales_receipt_key
BEGIN
    SELECT RAISE(ABORT,'Immutable receipt');
END;

CREATE TABLE sales_request (
    id TEXT PRIMARY KEY REFERENCES sales_entry(id),
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('void','refund','reverse','adjust')),
    resolved TEXT UNIQUE,
    FOREIGN KEY(organization_id,branch_id,id) REFERENCES sales_entry(organization_id,branch_id,id),
    FOREIGN KEY(organization_id,branch_id,resolved) REFERENCES sales_entry(organization_id,branch_id,id)
) STRICT;
CREATE INDEX sales_pending ON sales_request(organization_id,branch_id,id) WHERE resolved IS NULL;

CREATE TABLE sales_day (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    currency TEXT NOT NULL,
    day TEXT NOT NULL,
    gross INTEGER NOT NULL DEFAULT 0,
    refunds INTEGER NOT NULL DEFAULT 0,
    tickets INTEGER NOT NULL DEFAULT 0,
    identified INTEGER NOT NULL DEFAULT 0,
    remaining INTEGER NOT NULL DEFAULT 0,
    valid INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(organization_id,branch_id,currency,day),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id)
) STRICT;
CREATE TABLE sales_cohort (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    currency TEXT NOT NULL,
    day TEXT NOT NULL,
    member_id TEXT NOT NULL,
    tickets INTEGER NOT NULL,
    spend INTEGER NOT NULL,
    PRIMARY KEY(organization_id,branch_id,currency,day,member_id),
    FOREIGN KEY(organization_id,branch_id,currency,day) REFERENCES sales_day
) STRICT;
CREATE INDEX sales_recency ON sales_cohort(organization_id,branch_id,currency,member_id,day) WHERE tickets>0;
CREATE INDEX sales_period ON sales_cohort(organization_id,branch_id,currency,day,member_id,spend,tickets) WHERE tickets>0;
CREATE INDEX sales_segment ON loyalty_link(organization_id,branch_id,segmentation,member_id,customer_id);

CREATE TABLE sales_outbox (
    seq INTEGER PRIMARY KEY,
    id TEXT UNIQUE NOT NULL REFERENCES sales_entry(id),
    ts INTEGER NOT NULL,
    failed INTEGER NOT NULL DEFAULT 0 CHECK(failed IN (0,1))
) STRICT;
CREATE INDEX sales_ready ON sales_outbox(failed,seq);

-- The removable timeline indexes economic evidence without copying customer
-- identifiers into immutable transactions. It survives closure until erasure.
CREATE TABLE sales_subject (
    customer_id TEXT NOT NULL REFERENCES customer(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    portal INTEGER REFERENCES portal_event(seq) ON DELETE CASCADE,
    movement INTEGER REFERENCES loyalty_movement(seq),
    consent INTEGER REFERENCES loyalty_consent(seq),
    entry TEXT REFERENCES sales_entry(id),
    CHECK((portal IS NOT NULL)+(movement IS NOT NULL)+(consent IS NOT NULL)+(entry IS NOT NULL)=1),
    PRIMARY KEY(customer_id,position)
) STRICT;
CREATE INDEX sales_subject_portal ON sales_subject(portal) WHERE portal IS NOT NULL;
CREATE TRIGGER subject_portal AFTER INSERT ON portal_event
BEGIN
    INSERT INTO sales_subject(customer_id,position,portal)
    VALUES(NEW.customer_id,(SELECT coalesce(max(position),0)+1 FROM sales_subject WHERE customer_id=NEW.customer_id),NEW.seq);
END;
CREATE TRIGGER subject_points AFTER INSERT ON loyalty_movement
BEGIN
    INSERT INTO sales_subject(customer_id,position,movement)
    SELECT customer_id,(SELECT coalesce(max(position),0)+1 FROM sales_subject s WHERE s.customer_id=l.customer_id),NEW.seq
    FROM loyalty_link l WHERE organization_id=NEW.organization_id AND branch_id=NEW.branch_id AND member_id=NEW.member_id;
END;
CREATE TRIGGER subject_consent AFTER INSERT ON loyalty_consent
BEGIN
    INSERT INTO sales_subject(customer_id,position,consent)
    SELECT customer_id,(SELECT coalesce(max(position),0)+1 FROM sales_subject s WHERE s.customer_id=l.customer_id),NEW.seq
    FROM loyalty_link l WHERE organization_id=NEW.organization_id AND branch_id=NEW.branch_id AND member_id=NEW.member_id;
END;
CREATE TRIGGER subject_sale AFTER INSERT ON sales_entry WHEN NEW.member_id IS NOT NULL
BEGIN
    INSERT INTO sales_subject(customer_id,position,entry)
    SELECT customer_id,(SELECT coalesce(max(position),0)+1 FROM sales_subject s WHERE s.customer_id=l.customer_id),NEW.id
    FROM loyalty_link l WHERE organization_id=NEW.organization_id AND branch_id=NEW.branch_id AND member_id=NEW.member_id;
END;
CREATE TABLE sales_check (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    checked INTEGER NOT NULL,
    verified INTEGER NOT NULL,
    errors INTEGER NOT NULL,
    PRIMARY KEY(organization_id,branch_id),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id)
) STRICT;

CREATE TABLE sales_points (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    hour INTEGER NOT NULL,
    issued INTEGER NOT NULL,
    spent INTEGER NOT NULL,
    PRIMARY KEY(organization_id,branch_id,hour),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id)
) STRICT;
CREATE TRIGGER sales_point_rollup AFTER INSERT ON loyalty_movement
BEGIN
    INSERT INTO sales_points VALUES(NEW.organization_id,NEW.branch_id,NEW.ts/3600*3600,
        CASE WHEN NEW.kind IN ('purchase','visit','referral','adjustment') THEN max(0,NEW.points) ELSE 0 END,
        CASE WHEN NEW.kind='redemption' THEN -NEW.points ELSE 0 END)
    ON CONFLICT DO UPDATE SET issued=issued+excluded.issued,spent=spent+excluded.spent;
END;
CREATE INDEX sales_member_scope ON loyalty_member(organization_id,branch_id,active);
CREATE INDEX sales_balance ON loyalty_member(id,balance);
CREATE INDEX sales_expiring ON loyalty_lot(expires,member_id,remaining) WHERE remaining>0;
CREATE INDEX sales_debits ON loyalty_movement(operation_id,seq) WHERE kind='redemption';
CREATE INDEX sales_allocation_cover ON loyalty_allocation(debit,lot,points);
CREATE TABLE sales_verification (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    count INTEGER NOT NULL,
    last_ts INTEGER NOT NULL,
    PRIMARY KEY(organization_id,branch_id),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id)
) STRICT;
