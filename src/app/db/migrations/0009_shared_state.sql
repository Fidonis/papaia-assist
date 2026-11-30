-- State that assist-api and assist-core share (ADR 0019).
--
-- Settings of a person (FA-77): assist-api writes them from the settings
-- page, assist-core reads them at every turn, so the page and the chat use
-- the same levels.
CREATE TABLE assist.person_settings (
    person     text        PRIMARY KEY,
    body       jsonb       NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT, UPDATE ON assist.person_settings TO assist_api;
GRANT SELECT ON assist.person_settings TO assist_core;

-- Memory with insight (FA-52): the person sees and deletes entries on the
-- transparency page, and "forget that" deletes in the chat. Row visibility
-- still holds (AR-10): the caller sets assist.principal for the transaction.
-- A deleted row no longer passes the row rule, so deleting runs in a function
-- that only touches rows of that principal and writes the deletion log.
GRANT SELECT ON assist.memory_entries TO assist_api;

CREATE FUNCTION assist.memory_forget(p_id bigint) RETURNS boolean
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
REVOKE ALL ON FUNCTION assist.memory_forget(bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.memory_forget(bigint) TO assist_api, assist_core;
