CREATE TABLE campaign(
 id TEXT PRIMARY KEY, org TEXT NOT NULL, branch TEXT NOT NULL, host TEXT NOT NULL,
 program INTEGER NOT NULL, rules TEXT NOT NULL, state TEXT NOT NULL,
 version INTEGER NOT NULL, snapshot TEXT, closed INTEGER, effective INTEGER,
 FOREIGN KEY(org,branch,host) REFERENCES loyalty_scope(organization_id,branch_id,host_branch_id)
) STRICT;
CREATE TABLE campaign_interval(
 campaign TEXT NOT NULL REFERENCES campaign(id), first_seq INTEGER NOT NULL, last_seq INTEGER
) STRICT;
CREATE INDEX campaign_period ON campaign_interval(campaign,first_seq);
CREATE INDEX campaign_scope ON campaign(org,branch);
CREATE TABLE campaign_award(
 id TEXT PRIMARY KEY, campaign TEXT NOT NULL REFERENCES campaign(id),
 member TEXT NOT NULL REFERENCES loyalty_member(id), slot INTEGER NOT NULL,
 reward_id TEXT NOT NULL, expires INTEGER NOT NULL, state TEXT NOT NULL,
 proof TEXT NOT NULL UNIQUE, receipt TEXT UNIQUE, UNIQUE(campaign,member,slot)
) STRICT;
CREATE TABLE campaign_alias(
 campaign TEXT NOT NULL REFERENCES campaign(id), customer TEXT NOT NULL REFERENCES loyalty_link(customer_id) ON DELETE CASCADE,
 alias TEXT NOT NULL UNIQUE, PRIMARY KEY(campaign,customer)
) STRICT;
CREATE TRIGGER campaign_leave AFTER UPDATE OF segmentation ON loyalty_link WHEN NEW.segmentation=0
BEGIN
 DELETE FROM campaign_alias WHERE customer=NEW.customer_id;
END;
CREATE TABLE campaign_event(
 seq INTEGER PRIMARY KEY, campaign TEXT NOT NULL REFERENCES campaign(id),
 ts INTEGER NOT NULL, actor TEXT, action TEXT NOT NULL, subject TEXT, reason TEXT
) STRICT;
CREATE INDEX campaign_log ON campaign_event(campaign,seq);
CREATE TABLE campaign_policy(
 org TEXT NOT NULL, scope TEXT NOT NULL, version INTEGER NOT NULL,
 rules TEXT NOT NULL, actor TEXT NOT NULL, ts INTEGER NOT NULL,
 PRIMARY KEY(org,scope,version)
) STRICT;
CREATE TRIGGER campaign_seal BEFORE UPDATE OF org,branch,host,program,rules ON campaign
BEGIN
 SELECT RAISE(ABORT,'Immutable campaign');
END;
CREATE TRIGGER campaign_final BEFORE UPDATE ON campaign WHEN OLD.state='closed'
BEGIN
 SELECT RAISE(ABORT,'Final campaign');
END;
