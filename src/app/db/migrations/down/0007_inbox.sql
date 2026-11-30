-- Refuses while events wait: a step back must not lose them.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM assist.inbox WHERE state = 'open') THEN
        RAISE EXCEPTION 'open events exist; step back below 0007 refused';
    END IF;
END $$;
DROP TABLE assist.inbox;
