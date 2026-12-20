ALTER TABLE users ADD COLUMN presale INTEGER NOT NULL DEFAULT 0
    CHECK (presale=0 OR (presale=1 AND role='cashier'));

CREATE TABLE order_policy (
    org TEXT NOT NULL REFERENCES organizations(id),
    scope TEXT NOT NULL,
    version INTEGER NOT NULL,
    actor TEXT NOT NULL REFERENCES users(id),
    ts INTEGER NOT NULL,
    rules TEXT NOT NULL,
    PRIMARY KEY(org,scope,version)
) STRICT;

CREATE TABLE mobile_order (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL,
    branch TEXT NOT NULL,
    creator TEXT NOT NULL,
    version INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('draft','sent','taken','returned','sold','cancelled','expired')),
    expires INTEGER NOT NULL,
    token TEXT UNIQUE,
    lease INTEGER NOT NULL DEFAULT 0,
    shift TEXT REFERENCES sales_shift(id),
    details TEXT NOT NULL,
    sale TEXT UNIQUE REFERENCES sales_entry(id),
    CHECK ((sale IS NOT NULL) = (state='sold')),
    FOREIGN KEY(org,branch) REFERENCES branches(organization_id,id),
    FOREIGN KEY(org,creator) REFERENCES users(organization_id,id)
) STRICT;
CREATE INDEX order_queue ON mobile_order(org,branch,state,expires);
CREATE INDEX order_personal ON mobile_order(creator,expires DESC);

CREATE TABLE order_event (
    subject TEXT NOT NULL,
    version INTEGER NOT NULL,
    actor TEXT NOT NULL REFERENCES users(id),
    ts INTEGER NOT NULL,
    action TEXT NOT NULL,
    evidence TEXT NOT NULL,
    PRIMARY KEY(subject,version)
) STRICT;

CREATE TABLE pos_seller (
    branch TEXT NOT NULL REFERENCES branches(id),
    external TEXT NOT NULL,
    seller TEXT NOT NULL REFERENCES users(id),
    since INTEGER NOT NULL,
    actor TEXT NOT NULL REFERENCES users(id),
    PRIMARY KEY(branch,external)
) STRICT;

CREATE TABLE order_attempt (
    actor TEXT PRIMARY KEY REFERENCES users(id),
    minute INTEGER NOT NULL,
    attempts INTEGER NOT NULL
) STRICT;
