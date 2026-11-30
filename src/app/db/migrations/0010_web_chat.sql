-- Chat window of the web workplace (ADR 0020).
--
-- Only assist-api reads and writes the conversation: it is the channel
-- provider of the window, and assist-core reaches it over the signed channel
-- contract like any chat bridge. A conversation keeps the last 200 lines of a
-- person; older lines are deleted when a new one arrives. Deletion after the
-- period of DS-05 needs the schedule of Flow and is not built yet.
CREATE TABLE assist.web_chat_lines (
    seq    bigserial   PRIMARY KEY,
    person text        NOT NULL,
    sender text        NOT NULL CHECK (sender IN ('person', 'assistant')),
    body   text        NOT NULL,
    key    text        NOT NULL UNIQUE,
    at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX web_chat_lines_person ON assist.web_chat_lines (person, seq);

-- A person waits for an answer from sending until the answer or the end of
-- the turn without one.
CREATE TABLE assist.web_chat_waiting (
    person text        PRIMARY KEY,
    since  timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT, DELETE ON assist.web_chat_lines TO assist_api;
GRANT USAGE ON SEQUENCE assist.web_chat_lines_seq_seq TO assist_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON assist.web_chat_waiting TO assist_api;
