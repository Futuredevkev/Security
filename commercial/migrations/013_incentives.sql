CREATE TABLE incentive_event (
    seq INTEGER PRIMARY KEY,
    org TEXT NOT NULL,
    branch TEXT NOT NULL,
    plan TEXT NOT NULL,
    version INTEGER NOT NULL,
    actor TEXT NOT NULL,
    token TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    ts INTEGER NOT NULL,
    action TEXT NOT NULL,
    evidence TEXT NOT NULL,
    UNIQUE(plan,version),
    UNIQUE(actor,token),
    FOREIGN KEY(org,branch) REFERENCES branches(organization_id,id),
    FOREIGN KEY(org,actor) REFERENCES users(organization_id,id)
) STRICT;
CREATE INDEX incentive_scope ON incentive_event(org,branch,action,seq);
CREATE TRIGGER incentive_keep BEFORE DELETE ON incentive_event
BEGIN
    SELECT RAISE(ABORT,'Retain rehearsal evidence');
END;
CREATE TRIGGER incentive_seal BEFORE UPDATE ON incentive_event
BEGIN
    SELECT RAISE(ABORT,'Immutable rehearsal evidence');
END;
