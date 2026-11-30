-- Refuses while open cases exist: a step back must not lose them.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM assist.cases WHERE state = 'open') THEN
        RAISE EXCEPTION 'open cases exist; step back below 0005 refused';
    END IF;
END $$;
DROP TABLE assist.cases;
