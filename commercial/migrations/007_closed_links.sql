CREATE INDEX loyalty_closed_links
    ON loyalty_consent(organization_id,branch_id,host_branch_id,member_id)
    WHERE action='close';
