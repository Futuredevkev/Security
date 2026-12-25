CREATE TABLE portal_account (
    customer_id TEXT PRIMARY KEY REFERENCES customer(id) ON DELETE CASCADE,
    number TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    session TEXT UNIQUE,
    issued INTEGER NOT NULL,
    expires INTEGER NOT NULL
) STRICT;

CREATE TABLE portal_code (
    digest TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT,
    purpose TEXT NOT NULL CHECK (purpose IN ('invite','activate','physical','present','authorize')),
    created INTEGER NOT NULL,
    expires INTEGER NOT NULL CHECK (expires > created),
    reward_id TEXT,
    cost INTEGER CHECK (cost >= 0),
    register_id TEXT,
    program_version INTEGER,
    shift_id TEXT,
    CHECK ((purpose='invite') = (customer_id IS NULL)),
    CHECK ((purpose='authorize') = (reward_id IS NOT NULL AND cost IS NOT NULL AND register_id IS NOT NULL AND program_version IS NOT NULL AND shift_id IS NOT NULL)),
    UNIQUE (customer_id,purpose),
    FOREIGN KEY (organization_id,branch_id) REFERENCES branches(organization_id,id),
    FOREIGN KEY (organization_id,branch_id,customer_id)
        REFERENCES customer(organization_id,branch_id,id) ON DELETE CASCADE,
    FOREIGN KEY (organization_id,branch_id,register_id)
        REFERENCES registers(organization_id,branch_id,id)
) STRICT;
CREATE INDEX portal_expiry ON portal_code(expires);
CREATE INDEX portal_invites ON portal_code(organization_id,branch_id,purpose,expires);

CREATE TABLE portal_request (
    customer_id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    requested INTEGER NOT NULL,
    FOREIGN KEY (organization_id,branch_id,customer_id)
        REFERENCES customer(organization_id,branch_id,id) ON DELETE CASCADE
) STRICT;
CREATE INDEX portal_pending ON portal_request(organization_id,branch_id,customer_id);

CREATE TABLE portal_event (
    seq INTEGER PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customer(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    ts INTEGER NOT NULL,
    notice TEXT,
    decision INTEGER CHECK(decision IN (0,1)),
    CHECK ((notice IS NULL) = (decision IS NULL))
) STRICT;
CREATE INDEX portal_history ON portal_event(customer_id,seq);

CREATE TRIGGER portal_close AFTER UPDATE OF active ON customer WHEN NEW.active=0
BEGIN
    DELETE FROM portal_code WHERE customer_id=NEW.id;
    DELETE FROM portal_account WHERE customer_id=NEW.id;
    DELETE FROM portal_request WHERE customer_id=NEW.id;
END;
