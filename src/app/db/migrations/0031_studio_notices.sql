-- Notices of Studio in the chat window (F-ASS-15 Nr. 3, ADR 0069).
--
-- A notice of Studio is a line of the person's conversation like a notice of
-- Flow (migration 0015); its key is `studio:<delivery>`. The ids of shown
-- deliveries are kept per sending module, so the same id of Flow and of
-- Studio never stands for one another. Rows keep their 30 days.
ALTER TABLE assist.flow_notices ADD COLUMN origin text NOT NULL DEFAULT 'flow'
    CONSTRAINT flow_notices_origin_check CHECK (origin IN ('flow', 'studio'));
ALTER TABLE assist.flow_notices DROP CONSTRAINT flow_notices_pkey;
ALTER TABLE assist.flow_notices ADD CONSTRAINT flow_notices_pkey PRIMARY KEY (origin, delivery);
