-- Strict separation per person (ASS-02, F-ASS-02 no. 3, ADR 0040).
--
-- The conversation of the chat window gets the row rule the memory has had
-- since migration 0001: a service sees, writes and deletes only rows of the
-- person it set in `assist.principal` for its transaction; without one it
-- sees nothing. FORCE makes the rule hold for the owner of the tables too,
-- which runs the security definer functions such as the export.
ALTER TABLE assist.web_chat_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE assist.web_chat_lines FORCE ROW LEVEL SECURITY;
CREATE POLICY web_chat_lines_person ON assist.web_chat_lines
    USING (person = current_setting('assist.principal', true))
    WITH CHECK (person = current_setting('assist.principal', true));

ALTER TABLE assist.web_chat_waiting ENABLE ROW LEVEL SECURITY;
ALTER TABLE assist.web_chat_waiting FORCE ROW LEVEL SECURITY;
CREATE POLICY web_chat_waiting_person ON assist.web_chat_waiting
    USING (person = current_setting('assist.principal', true))
    WITH CHECK (person = current_setting('assist.principal', true));

-- The core passes the earlier lines of the person's own conversation to the
-- model call of that person (ASS-04, F-ASS-03). It only reads them: writing
-- and deleting stay with assist-api, so a deleted line is gone for both.
GRANT SELECT ON assist.web_chat_lines TO assist_core;
