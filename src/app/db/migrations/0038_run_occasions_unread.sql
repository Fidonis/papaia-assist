-- Reminders on the end of a Flow run and unread deliveries (ASS-15-A4, ASS-42-A1;
-- ADR 0066).
--
-- A rule on a run is a rule on an occasion like those of the archive: a
-- reminder with trigger `anlass` and one row in `assist.occasions`, under the
-- same row rule. Its operation is `run_end` on Flow's catalog entry of runs and
-- its condition only the run id; it plans no check job, the signed notice of
-- Flow about the end of the run plans its due job.
ALTER TABLE assist.occasions DROP CONSTRAINT occasions_operation_check;
ALTER TABLE assist.occasions ADD CONSTRAINT occasions_operation_check CHECK (
    (operation = 'search_documents')
    OR (
        operation = 'run_end'
        AND integration = 'flow.runs'
        AND mode = 'einmalig'
        AND condition ?& ARRAY['run']
        AND condition - 'run' = '{}'::jsonb
        AND condition ->> 'run' ~ '^[1-9][0-9]{0,18}$'
    )
);

-- A line of the chat window that delivers something (a reminder, a notice of
-- another module) counts as unread until the window has shown it to its
-- person. Lines that were there before count as read. assist-api sets the
-- mark and nothing else of a line.
ALTER TABLE assist.web_chat_lines ADD COLUMN read_at timestamptz DEFAULT now();
ALTER TABLE assist.web_chat_lines ALTER COLUMN read_at DROP DEFAULT;
CREATE INDEX web_chat_lines_unread ON assist.web_chat_lines (person, seq) WHERE read_at IS NULL;
GRANT UPDATE (read_at) ON assist.web_chat_lines TO assist_api;
