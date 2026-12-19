-- notify: allow the 'escalation' route target (oncall, then support_channel, then owner, then team).
ALTER TABLE console.notify_routes DROP CONSTRAINT IF EXISTS notify_routes_target_check;
ALTER TABLE console.notify_routes ADD CONSTRAINT notify_routes_target_check
    CHECK (target IN ('owner', 'oncall', 'support_channel', 'team', 'channel', 'escalation'));
