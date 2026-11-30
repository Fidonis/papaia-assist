-- The person writes a memory entry herself, without the model (F-ASS-09,
-- ME-48, ASS-47-A3): the button "Merken" of the chat window and "Eintrag
-- anlegen" in the personal area.
--
-- assist-api has no write right on the table. It calls this function, which
-- takes only the text, the kind, the room of origin and the expiry and sets
-- every other field: the person of the transaction as owner, the label
-- `persoenlich`, the purpose `personal_assistance`, confirmed and active.
-- The expiry is never later than the ceiling of 36 months (KE-19).
CREATE FUNCTION assist.memory_note(
    p_content text, p_kind text, p_origin_room text, p_expires timestamptz
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_owner text := current_setting('assist.principal', true);
    v_id bigint;
BEGIN
    IF v_owner IS NULL OR v_owner = '' THEN
        RAISE EXCEPTION 'assist.principal is not set';
    END IF;
    IF p_content IS NULL OR length(btrim(p_content)) = 0 OR length(p_content) > 2000 THEN
        RAISE EXCEPTION 'an entry holds 1 to 2000 characters';
    END IF;
    IF p_origin_room IS NULL OR length(p_origin_room) NOT BETWEEN 1 AND 300 THEN
        RAISE EXCEPTION 'an entry names the room it was written in';
    END IF;
    INSERT INTO assist.memory_entries (
        owner, content, kind, origin_room, origin_msg, origin_at, label, confirmed, derived,
        expires_at, purpose, data_class, created_at, state
    ) VALUES (
        v_owner, p_content, p_kind, p_origin_room, 'form', now(), 'persoenlich', true, false,
        LEAST(coalesce(p_expires, now() + interval '1095 days'), now() + interval '1095 days'),
        'personal_assistance', 1, now(), 'aktiv'
    ) RETURNING id INTO v_id;
    RETURN v_id;
END $$;

REVOKE ALL ON FUNCTION assist.memory_note(text, text, text, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.memory_note(text, text, text, timestamptz) TO assist_api;
