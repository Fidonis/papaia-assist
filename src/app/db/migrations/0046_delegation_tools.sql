-- Tools and workflows in the chat with the delegation `assist.tools` (ADR 0039).
--
-- `wording` is the text the person agreed to: 1, the purpose named the check of
-- references in reminders only; 2, it names tools and workflows in the chat too.
-- Existing rows keep 1 and give no token for a tool. The number is part of what
-- seals the token, so raising it here makes the row unusable.
ALTER TABLE assist.delegations ADD COLUMN wording integer NOT NULL DEFAULT 1
    CHECK (wording BETWEEN 1 AND 1000);

-- The gate notes the end of a registry grant it removes. A delegation takes its
-- place only for a person who never gave a registry grant, not for one who
-- withdrew it.
GRANT INSERT ON assist.grant_revocations TO assist_gate;
