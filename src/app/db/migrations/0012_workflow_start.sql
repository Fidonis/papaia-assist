-- Starting workflows of papaia Flow for the person (ADR 0029).

-- What the organisation released for the assistant. The pin names exactly
-- what was released; a workflow that changed is not offered until it is
-- released again. Only the gate reads and writes.
CREATE TABLE assist.workflow_releases (
    workflow    text        PRIMARY KEY,
    pin         text        NOT NULL,
    released_by text        NOT NULL,
    released_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE, DELETE ON assist.workflow_releases TO assist_gate;

-- A start the person has not confirmed yet: one per assistant and room,
-- never read after its end.
CREATE TABLE assist.workflow_drafts (
    assistant  text        NOT NULL,
    room       text        NOT NULL,
    body       jsonb       NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (assistant, room)
);
GRANT SELECT, INSERT, UPDATE, DELETE ON assist.workflow_drafts TO assist_core;
