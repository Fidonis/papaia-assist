-- The note on withheld content and the read mark of group rooms (F-ASS-20,
-- F-ASS-22; ADR 0057).
--
-- A note says that hits were left out of an answer for the asker; it holds
-- no text, only which answer line it stands under and which line was the
-- question. A read mark holds where the person last read (`seen`) and where
-- her visit before that ended (`since`), for "What did I miss?". Both rows
-- are the person's own: the rule shows and writes them only to her, and only
-- while she is a member of the room; they go with her membership, with the
-- answer line and with the room.
CREATE TABLE assist.room_notices (
    room     text        NOT NULL,
    line     bigint      NOT NULL REFERENCES assist.room_messages (seq) ON DELETE CASCADE,
    question bigint      NOT NULL,
    person   text        NOT NULL,
    at       timestamptz NOT NULL,
    PRIMARY KEY (line, person),
    FOREIGN KEY (room, person) REFERENCES assist.room_members (room, person) ON DELETE CASCADE
);
CREATE INDEX room_notices_room ON assist.room_notices (room, person);

CREATE TABLE assist.room_reads (
    room   text   NOT NULL,
    person text   NOT NULL,
    since  bigint NOT NULL CHECK (since >= 0),
    seen   bigint NOT NULL CHECK (seen >= since),
    PRIMARY KEY (room, person),
    FOREIGN KEY (room, person) REFERENCES assist.room_members (room, person) ON DELETE CASCADE
);

ALTER TABLE assist.room_notices ENABLE ROW LEVEL SECURITY;
ALTER TABLE assist.room_notices FORCE ROW LEVEL SECURITY;
CREATE POLICY room_notices_own ON assist.room_notices
    USING (person = current_setting('assist.principal', true) AND assist.room_member(room))
    WITH CHECK (person = current_setting('assist.principal', true) AND assist.room_member(room));

ALTER TABLE assist.room_reads ENABLE ROW LEVEL SECURITY;
ALTER TABLE assist.room_reads FORCE ROW LEVEL SECURITY;
CREATE POLICY room_reads_own ON assist.room_reads
    USING (person = current_setting('assist.principal', true) AND assist.room_member(room))
    WITH CHECK (person = current_setting('assist.principal', true) AND assist.room_member(room));

GRANT SELECT, INSERT, DELETE ON assist.room_notices TO assist_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON assist.room_reads TO assist_api;

-- The erasure of a leaver (ASS-11, ADR 0042) reaches the notes and read marks too.
CREATE OR REPLACE FUNCTION assist.person_erase(
    p_now timestamptz, p_after_days integer
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_person text := current_setting('assist.principal', true);
    v_now timestamptz := LEAST(p_now, now());
    v_left   assist.person_leavers%ROWTYPE;
    v_counts jsonb := '{}'::jsonb;
    v_n      integer;
BEGIN
    IF v_person IS NULL OR v_person = '' THEN
        RAISE EXCEPTION 'assist.principal is not set';
    END IF;
    IF p_after_days IS NULL OR p_after_days NOT BETWEEN 0 AND 90 THEN
        RAISE EXCEPTION 'a leaver is erased within 0 to 90 days';
    END IF;
    SELECT * INTO v_left FROM assist.person_leavers WHERE person = v_person FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'only a deactivated account is erased';
    END IF;
    IF v_left.erased_at IS NOT NULL THEN RETURN NULL; END IF;
    IF v_left.deactivated_at + make_interval(days => p_after_days) > v_now THEN
        RAISE EXCEPTION 'the leaver period has not passed';
    END IF;
    -- The person's log of memory operations and the owner index of her
    -- entries (ADR 0051); the index goes first, before the trigger empties it.
    DELETE FROM assist.memory_log WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('memory_log', v_n);
    DELETE FROM assist.memory_entry_owners WHERE owner = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('memory_entry_owners', v_n);
    -- Memory and conversation (row rule per person).
    WITH gone AS (DELETE FROM assist.memory_entries WHERE owner = v_person RETURNING id)
    INSERT INTO assist.memory_deletions (entry_id, owner, reason)
    SELECT id, v_person, 'leaver' FROM gone;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('memory_entries', v_n);
    DELETE FROM assist.memory_source_marks WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('memory_source_marks', v_n);
    DELETE FROM assist.web_chat_lines WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('web_chat_lines', v_n);
    DELETE FROM assist.web_chat_waiting WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('web_chat_waiting', v_n);
    DELETE FROM assist.flow_notices WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('flow_notices', v_n);
    DELETE FROM assist.person_settings WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('person_settings', v_n);
    -- Rules on an occasion and the documents they reported (ADR 0047).
    DELETE FROM assist.occasion_seen WHERE owner = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('occasion_seen', v_n);
    DELETE FROM assist.occasions WHERE owner = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('occasions', v_n);
    -- Reminders by time with their deliveries and due jobs (ADR 0041).
    DELETE FROM assist.reminder_deliveries
     WHERE reminder_id IN (SELECT id FROM assist.reminders WHERE owner = v_person);
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('reminder_deliveries', v_n);
    DELETE FROM assist.timer_jobs WHERE owner = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('timer_jobs', v_n);
    DELETE FROM assist.reminders WHERE owner = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('reminders', v_n);
    -- Cases with their follow-ups (the reminders) by the channel principal.
    DELETE FROM assist.cases WHERE principal = v_left.channel_principal;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('cases', v_n);
    -- Sealed credentials, delegations and revocations of the person.
    DELETE FROM assist.sealed_grants WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('sealed_grants', v_n);
    DELETE FROM assist.delegations WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('delegations', v_n);
    DELETE FROM assist.grant_revocations WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('grant_revocations', v_n);
    -- Tools of the platform: requests, switches and usage of the person.
    DELETE FROM assist.tool_persons WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('tool_persons', v_n);
    DELETE FROM assist.tool_off WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('tool_off', v_n);
    DELETE FROM assist.tool_usage WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('tool_usage', v_n);
    -- Group rooms (ADR 0054, 0057): the person's notes and read marks, her
    -- memberships, lines and waiting questions, the answers to them; a room
    -- nobody is left in goes with all its lines.
    DELETE FROM assist.room_notices WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('room_notices', v_n);
    DELETE FROM assist.room_reads WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('room_reads', v_n);
    DELETE FROM assist.room_asks WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('room_asks', v_n);
    DELETE FROM assist.room_messages WHERE author = v_person OR asked_by = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('room_messages', v_n);
    DELETE FROM assist.room_members WHERE person = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('room_members', v_n);
    UPDATE assist.rooms SET owner = '' WHERE owner = v_person;
    DELETE FROM assist.rooms r
     WHERE NOT EXISTS (SELECT 1 FROM assist.room_members m WHERE m.room = r.id);
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('rooms', v_n);
    -- State of the person's own core.
    DELETE FROM assist.workflow_drafts WHERE assistant = v_left.assistant;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('workflow_drafts', v_n);
    DELETE FROM assist.room_mutes WHERE assistant = v_left.assistant;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('room_mutes', v_n);
    UPDATE assist.person_leavers SET erased_at = v_now WHERE person = v_person;
    INSERT INTO assist.erasure_proofs (subject_ref, reason, at, counts)
    VALUES (encode(sha256(convert_to(v_person, 'UTF8')), 'hex'), 'leaver', v_now, v_counts);
    RETURN v_counts;
END $$;
REVOKE ALL ON FUNCTION assist.person_erase(timestamptz, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.person_erase(timestamptz, integer) TO assist_core;
