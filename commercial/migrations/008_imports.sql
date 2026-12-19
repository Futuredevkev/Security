CREATE TABLE pos_batch (
    seq INTEGER PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    register_id TEXT NOT NULL,
    shift_id TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,
    active INTEGER NOT NULL CHECK(active IN (0,1)),
    state TEXT NOT NULL,
    FOREIGN KEY(organization_id,branch_id,register_id,shift_id)
        REFERENCES sales_shift(organization_id,branch_id,register_id,id)
) STRICT;
CREATE UNIQUE INDEX pos_pending ON pos_batch(register_id) WHERE active=1;
CREATE INDEX pos_latest ON pos_batch(organization_id,branch_id,register_id,seq);
CREATE TABLE pos_posting (
    token TEXT NOT NULL REFERENCES pos_batch(token),
    sale TEXT NOT NULL UNIQUE REFERENCES sales_entry(id),
    PRIMARY KEY(token,sale)
) STRICT;
