-- Back to a conversation without card lines.
DELETE FROM assist.web_chat_lines WHERE sender = 'card';
ALTER TABLE assist.web_chat_lines DROP CONSTRAINT web_chat_lines_sender_check;
ALTER TABLE assist.web_chat_lines
    ADD CONSTRAINT web_chat_lines_sender_check
    CHECK (sender IN ('person', 'assistant', 'notice', 'error'));
