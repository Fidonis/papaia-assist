-- Back to delegations without the number of their text. Tokens sealed for text 2
-- do not open any more; their persons grant again.
REVOKE INSERT ON assist.grant_revocations FROM assist_gate;
ALTER TABLE assist.delegations DROP COLUMN wording;
