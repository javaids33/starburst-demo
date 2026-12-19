-- llm_gateway: per-user daily request/token counters (rate limit).
CREATE TABLE IF NOT EXISTS llm_gateway_usage (
    user_name text   NOT NULL,
    day       date   NOT NULL,
    requests  int    NOT NULL DEFAULT 0,
    tokens    bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (user_name, day)
);
