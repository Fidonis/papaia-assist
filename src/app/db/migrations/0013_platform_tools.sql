-- Tool servers of the platform for the assistant (ADR 0032). Only the gate
-- reads and writes these tables.

-- What the organisation released: one tool of one server, with the pin of
-- what was released, for everyone ('all') or for persons it names ('persons').
CREATE TABLE assist.tool_releases (
    server      text        NOT NULL,
    tool        text        NOT NULL,
    pin         text        NOT NULL,
    scope       text        NOT NULL CHECK (scope IN ('all', 'persons')),
    released_by text        NOT NULL,
    released_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (server, tool)
);

-- A person's request for a tool released on request, and the decision.
CREATE TABLE assist.tool_persons (
    server     text        NOT NULL,
    tool       text        NOT NULL,
    person     text        NOT NULL,
    name       text        NOT NULL DEFAULT '',
    state      text        NOT NULL CHECK (state IN ('requested', 'granted')),
    decided_by text,
    changed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (server, tool, person),
    FOREIGN KEY (server, tool) REFERENCES assist.tool_releases ON DELETE CASCADE
);

-- Servers a person switched off for their own assistant.
CREATE TABLE assist.tool_off (
    person text NOT NULL,
    server text NOT NULL,
    PRIMARY KEY (person, server)
);

-- Calls per person, day, tool and outcome: for the daily limit and for the
-- person's own insight. No arguments, no results, no single calls.
CREATE TABLE assist.tool_usage (
    person  text    NOT NULL,
    day     date    NOT NULL,
    server  text    NOT NULL,
    tool    text    NOT NULL,
    outcome text    NOT NULL,
    calls   integer NOT NULL DEFAULT 0,
    PRIMARY KEY (person, day, server, tool, outcome)
);

GRANT SELECT, INSERT, UPDATE, DELETE
    ON assist.tool_releases, assist.tool_persons, assist.tool_off, assist.tool_usage
    TO assist_gate;
