-- Back to notices of Flow only: notices of Studio go, the ids of their
-- deliveries with them.
DELETE FROM assist.web_chat_lines WHERE sender = 'notice' AND key LIKE 'studio:%';
DELETE FROM assist.flow_notices WHERE origin <> 'flow';
ALTER TABLE assist.flow_notices DROP CONSTRAINT flow_notices_pkey;
ALTER TABLE assist.flow_notices ADD CONSTRAINT flow_notices_pkey PRIMARY KEY (delivery);
ALTER TABLE assist.flow_notices DROP COLUMN origin;
