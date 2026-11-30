-- Messages of pattern 8 in the chat window (ASS-46, ADR 0045).
--
-- An error line keeps the code and the correlation id only ("<code> <id>"),
-- never a text: assist-api builds the message in the person's language when
-- the window shows it. The line lives and goes like every other line of the
-- conversation (migration 0010).
ALTER TABLE assist.web_chat_lines DROP CONSTRAINT web_chat_lines_sender_check;
ALTER TABLE assist.web_chat_lines
    ADD CONSTRAINT web_chat_lines_sender_check
    CHECK (sender IN ('person', 'assistant', 'notice', 'error'));
