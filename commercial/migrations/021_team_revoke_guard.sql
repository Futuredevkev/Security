DROP TRIGGER IF EXISTS team_revoke;
CREATE TRIGGER team_revoke AFTER UPDATE ON users
WHEN OLD.active!=NEW.active
    OR OLD.branch_id IS NOT NEW.branch_id
    OR OLD.role!=NEW.role
    OR OLD.presale!=NEW.presale
BEGIN
    UPDATE team_goal SET revoked=1 WHERE worker=NEW.id AND revoked=0
        AND shift IN (SELECT id FROM sales_shift WHERE actor_id=NEW.id AND closed IS NULL);
END;
