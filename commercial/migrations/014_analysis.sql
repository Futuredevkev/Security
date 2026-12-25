CREATE TABLE analysis_policy(
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    module TEXT NOT NULL CHECK(module IN ('forecast','capacity','outcomes','rates')),
    paused INTEGER NOT NULL CHECK(paused IN (0,1)),
    version INTEGER NOT NULL CHECK(version>0),
    PRIMARY KEY(organization_id,branch_id,module),
    FOREIGN KEY(organization_id,branch_id) REFERENCES branches(organization_id,id)
) STRICT;
