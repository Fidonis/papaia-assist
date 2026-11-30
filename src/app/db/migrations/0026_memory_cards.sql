-- Cards of remembering in the chat window (F-ASS-08, ADR 0049).
--
-- A card line keeps the card's code, its label and the content
-- ("<code> <label> <content>"); assist-api draws the card in the person's
-- language when the window shows it. The line lives and goes like every other
-- line of the conversation (migration 0010).
ALTER TABLE assist.web_chat_lines DROP CONSTRAINT web_chat_lines_sender_check;
ALTER TABLE assist.web_chat_lines
    ADD CONSTRAINT web_chat_lines_sender_check
    CHECK (sender IN ('person', 'assistant', 'notice', 'error', 'card'));
