-- Reviews that a person did outside the application before real use
CREATE TABLE readiness_review (
    organization_id TEXT NOT NULL,
    feature TEXT NOT NULL,
    condition TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    note TEXT NOT NULL CHECK(length(note) BETWEEN 3 AND 200),
    ts INTEGER NOT NULL,
    PRIMARY KEY(organization_id,feature,condition),
    FOREIGN KEY(organization_id,actor_id) REFERENCES users(organization_id,id)
) STRICT;
CREATE INDEX readiness_review_actor ON readiness_review(organization_id,actor_id);
