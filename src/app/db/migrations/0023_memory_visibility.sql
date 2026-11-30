-- Use an entry only where its source would be visible (ASS-07, ADR 0046).
--
-- Before a `quelle` entry goes into a model request, assist-core asks the
-- source's tool server with `check_access` whether the person may still read
-- it. On "not allowed" the entry is blocked: it is never used again and shows
-- in My area as no longer used, where the person can delete it. Only the
-- state changes; the content is neither read nor written here.
CREATE FUNCTION assist.memory_block(p_id bigint) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_owner text := current_setting('assist.principal', true);
BEGIN
    IF v_owner IS NULL OR v_owner = '' THEN
        RAISE EXCEPTION 'assist.principal is not set';
    END IF;
    UPDATE assist.memory_entries
       SET state = 'gesperrt'
     WHERE id = p_id AND owner = v_owner AND state = 'aktiv' AND label = 'quelle';
    RETURN FOUND;
END $$;
REVOKE ALL ON FUNCTION assist.memory_block(bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.memory_block(bigint) TO assist_core;
