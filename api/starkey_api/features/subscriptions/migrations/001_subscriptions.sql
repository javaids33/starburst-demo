-- subscriptions: personal subscriptions to failures of a table/view and everything upstream of it.
CREATE TABLE IF NOT EXISTS subscriptions_subs (
    id               bigserial PRIMARY KEY,
    subject_fqn      text NOT NULL,
    subscriber       text NOT NULL,
    channel_id       bigint,
    include_upstream boolean NOT NULL DEFAULT true,
    kinds            text[] NOT NULL DEFAULT '{}',
    min_severity     text NOT NULL DEFAULT 'info' CHECK (min_severity IN ('info', 'warning', 'critical')),
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS subscriptions_subs_uniq
    ON subscriptions_subs (subject_fqn, subscriber, COALESCE(channel_id, 0));
CREATE INDEX IF NOT EXISTS subscriptions_subs_subscriber_idx ON subscriptions_subs (subscriber);

CREATE TABLE IF NOT EXISTS subscriptions_deliveries (
    sub_id      bigint NOT NULL,
    incident_id bigint NOT NULL,
    sent_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (sub_id, incident_id)
);
