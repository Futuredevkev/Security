CREATE TABLE synthetic_template (
    organization_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    customer_id TEXT PRIMARY KEY,
    fixture INTEGER NOT NULL CHECK(fixture BETWEEN 0 AND 65535),
    enrolled INTEGER NOT NULL,
    expires INTEGER NOT NULL CHECK(expires = enrolled + 900),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 10),
    FOREIGN KEY(organization_id,branch_id,customer_id)
        REFERENCES customer(organization_id,branch_id,id) ON DELETE CASCADE
) STRICT;
CREATE INDEX synthetic_expiry ON synthetic_template(organization_id,branch_id,expires);
CREATE TRIGGER synthetic_invalidate AFTER UPDATE OF digest,active ON customer
WHEN NEW.digest IS NOT OLD.digest OR NEW.active = 0
BEGIN
    DELETE FROM synthetic_template WHERE customer_id = OLD.id;
END;
