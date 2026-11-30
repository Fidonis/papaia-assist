-- Back to marking a forgotten entry; the rows deleted for good stay deleted.
REVOKE DELETE ON assist.reminders FROM assist_api;
DROP FUNCTION assist.memory_correct(bigint, text, text);
DROP FUNCTION assist.memory_forget_all();
CREATE OR REPLACE FUNCTION assist.memory_forget(p_id bigint) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_owner text := current_setting('assist.principal', true);
BEGIN
    IF v_owner IS NULL OR v_owner = '' THEN
        RAISE EXCEPTION 'assist.principal is not set';
    END IF;
    UPDATE assist.memory_entries SET deleted_at = now()
     WHERE id = p_id AND owner = v_owner AND deleted_at IS NULL;
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    INSERT INTO assist.memory_deletions (entry_id, owner) VALUES (p_id, v_owner);
    RETURN true;
END $$;
