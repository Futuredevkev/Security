CREATE TABLE customer (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    id TEXT NOT NULL PRIMARY KEY,
    name TEXT NOT NULL,
    sort_key TEXT NOT NULL,
    language TEXT NOT NULL CHECK(language IN ('en','es-UY')),
    created INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    visits INTEGER NOT NULL CHECK(visits IN (0,1)),
    digest TEXT UNIQUE,
    count INTEGER NOT NULL DEFAULT 0 CHECK(count >= 0),
    last INTEGER,
    CHECK(active OR (visits=0 AND digest IS NULL)),
    CHECK((count=0) = (last IS NULL)),
    UNIQUE(organization_id,branch_id,id),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id)
) STRICT;
CREATE INDEX customer_directory ON customer(organization_id,branch_id,sort_key,id);

CREATE INDEX customer_active_directory ON customer(organization_id,branch_id,sort_key,id) WHERE active=1;

CREATE UNIQUE INDEX register_scope ON registers(organization_id,branch_id,id);
CREATE TABLE customer_event (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    action TEXT NOT NULL,
    ts INTEGER NOT NULL,
    actor_id TEXT,
    register_id TEXT,
    notice TEXT,
    decision INTEGER CHECK(decision IN (0,1)),
    PRIMARY KEY(organization_id,branch_id,customer_id,seq),
    CHECK((notice IS NULL) = (decision IS NULL)),
    CHECK((actor_id IS NULL) = (action='restore')),
    FOREIGN KEY(organization_id,branch_id,customer_id)
        REFERENCES customer(organization_id,branch_id,id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id),
    FOREIGN KEY(organization_id,branch_id,register_id)
        REFERENCES registers(organization_id,branch_id,id)
) STRICT;
