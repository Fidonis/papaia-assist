-- The person views, corrects and deletes her memory in the personal area
-- (ASS-08, ASS-09, ADR 0043).
--
-- Forgetting deletes the row for good: nothing of the content stays in a
-- table or an index of the module. The deletion log keeps id, owner and the
-- reason, so a restore applies the deletion again. Rows the old function only
-- marked lose their content in this step.
ALTER TABLE assist.memory_entries NO FORCE ROW LEVEL SECURITY;
DELETE FROM assist.memory_entries
 WHERE deleted_at IS NOT NULL;
ALTER TABLE assist.memory_entries FORCE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION assist.memory_forget(p_id bigint) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_owner text := current_setting('assist.principal', true);
BEGIN
    IF v_owner IS NULL OR v_owner = '' THEN
        RAISE EXCEPTION 'assist.principal is not set';
    END IF;
    DELETE FROM assist.memory_entries WHERE id = p_id AND owner = v_owner;
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    INSERT INTO assist.memory_deletions (entry_id, owner) VALUES (p_id, v_owner);
    RETURN true;
END $$;

-- Every entry of the person at once; the log names each id.
CREATE FUNCTION assist.memory_forget_all() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_owner text := current_setting('assist.principal', true);
    v_count integer;
BEGIN
    IF v_owner IS NULL OR v_owner = '' THEN
        RAISE EXCEPTION 'assist.principal is not set';
    END IF;
    WITH gone AS (
        DELETE FROM assist.memory_entries WHERE owner = v_owner RETURNING id
    )
    INSERT INTO assist.memory_deletions (entry_id, owner) SELECT id, v_owner FROM gone;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END $$;

-- The person corrects the content of her entry. The change applies only to
-- the content she read (`p_expected`), so a second change from an older page
-- changes nothing. Origin (also `derived`), label, purpose and expiry stay
-- as they are; `confirmed` records that the person stands by the content.
CREATE FUNCTION assist.memory_correct(p_id bigint, p_expected text, p_content text)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_owner text := current_setting('assist.principal', true);
BEGIN
    IF v_owner IS NULL OR v_owner = '' THEN
        RAISE EXCEPTION 'assist.principal is not set';
    END IF;
    IF p_content IS NULL OR length(btrim(p_content)) NOT BETWEEN 1 AND 2000 THEN
        RAISE EXCEPTION 'an entry holds 1 to 2000 characters';
    END IF;
    UPDATE assist.memory_entries
       SET content = p_content, confirmed = true
     WHERE id = p_id AND owner = v_owner AND content = p_expected AND state <> 'geloescht';
    RETURN FOUND;
END $$;

REVOKE ALL ON FUNCTION assist.memory_forget_all() FROM PUBLIC;
REVOKE ALL ON FUNCTION assist.memory_correct(bigint, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.memory_forget_all() TO assist_api;
GRANT EXECUTE ON FUNCTION assist.memory_correct(bigint, text, text) TO assist_api;

-- The person deletes her reminders; their jobs and deliveries follow by the
-- foreign key. The row rule keeps it to her own.
GRANT DELETE ON assist.reminders TO assist_api;
