CREATE TABLE team_goal (
    seq INTEGER PRIMARY KEY,
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    register_id TEXT NOT NULL,
    shift TEXT NOT NULL UNIQUE,
    badge TEXT NOT NULL UNIQUE,
    worker TEXT NOT NULL REFERENCES users(id),
    proposer TEXT NOT NULL REFERENCES users(id),
    hours INTEGER NOT NULL CHECK(hours BETWEEN 1 AND 12),
    target INTEGER NOT NULL CHECK(target BETWEEN 1 AND 60),
    revoked INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(organization_id,branch_id,register_id,shift)
        REFERENCES sales_shift(organization_id,branch_id,register_id,id)
) STRICT;
CREATE INDEX team_history ON team_goal(organization_id,branch_id,register_id,seq);
CREATE INDEX team_personal ON team_goal(organization_id,branch_id,register_id,worker,seq);
CREATE INDEX team_active ON team_goal(worker) WHERE revoked=0;
CREATE TRIGGER team_revoke AFTER UPDATE ON users
BEGIN
    UPDATE team_goal SET revoked=1 WHERE worker=NEW.id AND revoked=0
        AND shift IN (SELECT id FROM sales_shift WHERE actor_id=NEW.id AND closed IS NULL);
END;
CREATE TABLE team_event (
    seq INTEGER PRIMARY KEY,
    shift TEXT NOT NULL REFERENCES team_goal(shift),
    actor TEXT NOT NULL REFERENCES users(id),
    token TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    action TEXT NOT NULL,
    ts INTEGER NOT NULL,
    reason TEXT,
    cutoff INTEGER,
    sale TEXT UNIQUE REFERENCES sales_entry(id),
    UNIQUE(actor,token)
) STRICT;
CREATE INDEX team_timeline ON team_event(shift,seq);
CREATE TRIGGER team_keep BEFORE DELETE ON team_event
BEGIN
    SELECT RAISE(ABORT,'Retain team evidence');
END;
CREATE TRIGGER team_seal BEFORE UPDATE ON team_event
BEGIN
    SELECT RAISE(ABORT,'Immutable team event');
END;
