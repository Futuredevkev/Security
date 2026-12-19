CREATE TABLE organizations (
    id TEXT NOT NULL PRIMARY KEY,
    name TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'UYU',
    timezone TEXT NOT NULL DEFAULT 'America/Montevideo',
    version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0)
) STRICT;

CREATE TABLE businesses (
    id TEXT NOT NULL PRIMARY KEY,
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    name TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, name COLLATE NOCASE)
) STRICT;

CREATE TABLE branches (
    id TEXT NOT NULL PRIMARY KEY,
    organization_id TEXT NOT NULL,
    business_id TEXT NOT NULL,
    name TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
    FOREIGN KEY (organization_id, business_id) REFERENCES businesses(organization_id, id),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, business_id, name COLLATE NOCASE)
) STRICT;

CREATE TABLE installations (
    id TEXT NOT NULL PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    name TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
    FOREIGN KEY (organization_id, branch_id) REFERENCES branches(organization_id, id),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, branch_id, name COLLATE NOCASE)
) STRICT;
CREATE INDEX installations_branch ON installations(organization_id, branch_id, id);

CREATE TABLE registers (
    id TEXT NOT NULL PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    name TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
    FOREIGN KEY (organization_id, branch_id) REFERENCES branches(organization_id, id),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, branch_id, name COLLATE NOCASE)
) STRICT;
CREATE INDEX registers_branch ON registers(organization_id, branch_id, id);

CREATE TABLE users (
    id TEXT NOT NULL PRIMARY KEY,
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    username TEXT NOT NULL COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'manager', 'cashier')),
    branch_id TEXT,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
    CHECK ((role IN ('manager', 'cashier')) = (branch_id IS NOT NULL)),
    FOREIGN KEY (organization_id, branch_id) REFERENCES branches(organization_id, id),
    UNIQUE (organization_id, id),
    UNIQUE (organization_id, username)
) STRICT;
CREATE INDEX users_branch ON users(organization_id, branch_id, id);

CREATE TABLE sessions (
    id TEXT NOT NULL PRIMARY KEY,
    organization_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    expires INTEGER NOT NULL,
    FOREIGN KEY (organization_id, user_id) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX sessions_user ON sessions(organization_id, user_id, expires);
CREATE INDEX sessions_expiry ON sessions(expires);

CREATE TABLE audit (
    seq INTEGER NOT NULL,
    branch_seq INTEGER,
    organization_id TEXT NOT NULL,
    branch_id TEXT,
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    FOREIGN KEY (organization_id, actor_id) REFERENCES users(organization_id, id),
    FOREIGN KEY (organization_id, branch_id) REFERENCES branches(organization_id, id)
) STRICT;
CREATE UNIQUE INDEX audit_org ON audit(organization_id, seq);
CREATE UNIQUE INDEX audit_branch ON audit(organization_id, branch_id, branch_seq);
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit
BEGIN
    SELECT RAISE(ABORT, 'Audit entries are immutable');
END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit
BEGIN
    SELECT RAISE(ABORT, 'Audit entries are immutable');
END;

CREATE TABLE commands (
    organization_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    result TEXT NOT NULL,
    ts INTEGER NOT NULL,
    PRIMARY KEY (organization_id, user_id, key),
    FOREIGN KEY (organization_id, user_id) REFERENCES users(organization_id, id)
) STRICT;
CREATE INDEX commands_age ON commands(ts);

CREATE TABLE integration (
    organization_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    source TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (organization_id, installation_id),
    FOREIGN KEY (organization_id, installation_id) REFERENCES installations(organization_id, id)
) STRICT;
