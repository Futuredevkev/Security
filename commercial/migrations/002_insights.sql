CREATE TABLE access_revision (
    organization_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    access_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    source TEXT NOT NULL,
    camera TEXT NOT NULL,
    outside TEXT NOT NULL,
    inside TEXT NOT NULL CHECK (inside <> outside),
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0,1)),
    calibration INTEGER NOT NULL CHECK (calibration IN (0,1)),
    effective REAL NOT NULL,
    current INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (organization_id, installation_id, access_id, version),
    FOREIGN KEY (organization_id, installation_id) REFERENCES installations(organization_id,id)
) STRICT;
CREATE UNIQUE INDEX primary_access ON access_revision(organization_id,installation_id,camera) WHERE current=1 AND enabled=1;
CREATE UNIQUE INDEX current_access ON access_revision(organization_id,installation_id,access_id) WHERE current=1;

CREATE TABLE observation_receipt (
    organization_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    ts REAL NOT NULL,
    PRIMARY KEY (organization_id,installation_id,fingerprint),
    FOREIGN KEY (organization_id,installation_id) REFERENCES installations(organization_id,id)
) STRICT;
CREATE INDEX receipt_time ON observation_receipt(ts);

CREATE TABLE crossing (
    organization_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    access_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    track TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    direction INTEGER NOT NULL CHECK (direction IN (-1,1)),
    ts REAL NOT NULL,
    PRIMARY KEY (organization_id,installation_id,access_id,version,track,sequence,direction),
    FOREIGN KEY (organization_id,installation_id,access_id,version) REFERENCES access_revision
) STRICT;
CREATE INDEX crossing_time ON crossing(ts);

CREATE TABLE flow_bucket (
    organization_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    access_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    ts INTEGER NOT NULL,
    entries INTEGER NOT NULL DEFAULT 0,
    exits INTEGER NOT NULL DEFAULT 0,
    incomplete INTEGER NOT NULL DEFAULT 0,
    ambiguous INTEGER NOT NULL DEFAULT 0,
    late INTEGER NOT NULL DEFAULT 0,
    gaps INTEGER NOT NULL DEFAULT 0,
    visits INTEGER NOT NULL DEFAULT 0,
    visit_seconds REAL NOT NULL DEFAULT 0,
    samples INTEGER NOT NULL DEFAULT 0,
    dwell_seconds REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (organization_id,installation_id,access_id,version,ts),
    FOREIGN KEY (organization_id,installation_id,access_id,version) REFERENCES access_revision
) STRICT;
CREATE INDEX flow_history ON flow_bucket(organization_id,installation_id,ts);
CREATE INDEX flow_age ON flow_bucket(ts);

CREATE TABLE occupancy (
    organization_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    anchor REAL NOT NULL,
    people INTEGER NOT NULL,
    valid INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (organization_id,installation_id),
    FOREIGN KEY (organization_id,installation_id) REFERENCES installations(organization_id,id)
) STRICT;

CREATE TABLE reconciliation (
    organization_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    previous INTEGER,
    people INTEGER NOT NULL,
    reason TEXT NOT NULL,
    ts REAL NOT NULL,
    actor TEXT NOT NULL,
    PRIMARY KEY (organization_id,installation_id,version),
    FOREIGN KEY (organization_id,installation_id) REFERENCES installations(organization_id,id)
) STRICT;
