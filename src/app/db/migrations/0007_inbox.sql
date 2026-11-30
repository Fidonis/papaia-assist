-- Events taken by the inlet of assist-core wait here until they are handled,
-- so a restart loses none (NF-09). The key (source, id) also drops a repeat
-- that arrives after a restart, when the inlet's memory is gone. A handled
-- event keeps no content (body '{}'), so the table needs no export (DS-08).
CREATE TABLE assist.inbox (
    source      text        NOT NULL,
    id          text        NOT NULL,
    type        text        NOT NULL,
    body        jsonb       NOT NULL,
    state       text        NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'done')),
    received_at timestamptz NOT NULL DEFAULT now(),
    done_at     timestamptz,
    PRIMARY KEY (source, id)
);
CREATE INDEX inbox_open ON assist.inbox (received_at) WHERE state = 'open';

GRANT SELECT, INSERT, UPDATE ON assist.inbox TO assist_core;
