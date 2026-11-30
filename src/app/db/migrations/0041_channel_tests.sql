-- The count of test messages for the chat window (F-ASS-15, MF-12).
--
-- My area asks assist-api for a test message; at most 3 per person within
-- 10 minutes, also across a restart of assist-api. One row per accepted test
-- message: a digest of the person (`app.core.channel_test.mark`) and the
-- time. No person, no text. assist-api deletes the rows older than the
-- window on every count; an advisory lock per digest keeps two calls at once
-- from both passing the limit.
CREATE TABLE assist.channel_tests (
    mark text        NOT NULL CHECK (mark ~ '^[0-9a-f]{64}$'),
    at   timestamptz NOT NULL
);
CREATE INDEX channel_tests_mark_at ON assist.channel_tests (mark, at);
CREATE INDEX channel_tests_at ON assist.channel_tests (at);

GRANT SELECT, INSERT, DELETE ON assist.channel_tests TO assist_api;
