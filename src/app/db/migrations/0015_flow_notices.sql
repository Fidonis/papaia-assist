-- Notices of workflows in the chat window (ADR 0034).
--
-- A notification of Flow becomes a line of the person's conversation that
-- neither the person nor the assistant wrote. Its link was checked against the
-- configured console before it was kept. The line lives and goes like every
-- other line of the conversation (migration 0010).
ALTER TABLE assist.web_chat_lines DROP CONSTRAINT web_chat_lines_sender_check;
ALTER TABLE assist.web_chat_lines
    ADD CONSTRAINT web_chat_lines_sender_check CHECK (sender IN ('person', 'assistant', 'notice'));
ALTER TABLE assist.web_chat_lines ADD COLUMN link text NOT NULL DEFAULT '';

-- Ids of the deliveries that were shown: Flow sends a delivery again under
-- the same id, also days later by the hand of its operator. A repeat is
-- answered without a second line. Only assist-api reads and writes; rows
-- older than 30 days go when a new notice arrives.
CREATE TABLE assist.flow_notices (
    delivery text        PRIMARY KEY,
    person   text        NOT NULL,
    at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX flow_notices_at ON assist.flow_notices (at);
CREATE INDEX flow_notices_person ON assist.flow_notices (person);

GRANT SELECT, INSERT, DELETE ON assist.flow_notices TO assist_api;
