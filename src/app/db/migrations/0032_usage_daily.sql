-- Usage figures without persons (ASS-37, F-ASS-31, GV-28; ADR 0056).

-- Sums per day, function and catalog entry: calls and different persons,
-- never who. Code writes them at the end of a step; the administration reads
-- only sums over at least five persons through assist-api.
CREATE TABLE assist.usage_daily (
    day      date    NOT NULL,
    function text    NOT NULL CHECK (function IN ('conversations', 'tool_calls', 'reminders')),
    item     text    NOT NULL DEFAULT '' CHECK (length(item) <= 129),
    count    bigint  NOT NULL CHECK (count >= 0),
    persons  integer NOT NULL CHECK (persons >= 0),
    PRIMARY KEY (day, function, item),
    CHECK ((function = 'tool_calls') = (item <> ''))
);

-- A digest of row and person, so a person counts once per row. Kept for the
-- current and the previous day only; it names neither the row nor the person.
CREATE TABLE assist.usage_seen (
    day  date NOT NULL,
    mark text NOT NULL CHECK (mark ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (day, mark)
);

-- assist-core counts conversations, assist-gate tool calls, assist-api
-- reminders; the update of a row reads it back. Only assist-api reports.
GRANT SELECT, INSERT, UPDATE ON assist.usage_daily TO assist_api, assist_core, assist_gate;
GRANT SELECT, INSERT, DELETE ON assist.usage_seen TO assist_api, assist_core, assist_gate;
