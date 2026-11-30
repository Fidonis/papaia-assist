-- Open cases live in assist-db, so a restart or an upgrade loses none
-- (NF-09, OP-06). Only assist-core reads and writes them.
CREATE TABLE assist.cases (
    id         text        PRIMARY KEY,
    principal  text        NOT NULL,
    channel    text        NOT NULL,
    data_class text        NOT NULL,
    state      text        NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'closed')),
    opened_at  timestamptz NOT NULL DEFAULT now(),
    closed_at  timestamptz
);
CREATE INDEX cases_open ON assist.cases (principal) WHERE state = 'open';

GRANT SELECT, INSERT, UPDATE ON assist.cases TO assist_core;
