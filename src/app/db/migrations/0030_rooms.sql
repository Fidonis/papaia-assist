-- Group rooms of the chat window (F-ASS-17, F-ASS-19; sicherheit 2.4; ADR 0054).
--
-- A room, its members, its lines and the questions to the assistant that wait
-- for their answer. Every table has a row rule: a service sees and writes rows
-- of a room only while the person it set in `assist.principal` for its
-- transaction is a member of that room (ASS-21-A3). Membership is answered by
-- `assist.room_member`, a security definer function of the owner, which reads
-- the member table past its own rule; the owner runs only the functions below.
-- Only assist-api reads and writes rooms; assist-core reaches them over the
-- signed channel contract like any chat bridge.
CREATE TABLE assist.rooms (
    id         text        PRIMARY KEY CHECK (id ~ '^[0-9a-f]{32}$'),
    name       text        NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    -- Who created the room; named in her export and blanked by her erasure.
    owner      text        NOT NULL,
    created_at timestamptz NOT NULL
);

CREATE TABLE assist.room_members (
    room      text        NOT NULL REFERENCES assist.rooms (id) ON DELETE CASCADE,
    person    text        NOT NULL,
    name      text        NOT NULL CHECK (char_length(name) <= 200),
    manager   boolean     NOT NULL DEFAULT false,
    joined_at timestamptz NOT NULL,
    PRIMARY KEY (room, person)
);
CREATE INDEX room_members_person ON assist.room_members (person);

-- A line a person wrote, or an answer of the assistant with its audience
-- stamp `{members, computed_at, procedure_per_source}`; `asked_by` names whose
-- question it answers.
CREATE TABLE assist.room_messages (
    seq      bigserial   PRIMARY KEY,
    room     text        NOT NULL REFERENCES assist.rooms (id) ON DELETE CASCADE,
    sender   text        NOT NULL CHECK (sender IN ('person', 'assistant')),
    author   text        NOT NULL,
    body     text        NOT NULL CHECK (char_length(body) <= 8000),
    key      text        NOT NULL UNIQUE,
    audience jsonb,
    asked_by text        NOT NULL DEFAULT '',
    at       timestamptz NOT NULL DEFAULT now(),
    CHECK ((sender = 'assistant') = (audience IS NOT NULL))
);
CREATE INDEX room_messages_room ON assist.room_messages (room, seq);
CREATE INDEX room_messages_at ON assist.room_messages (at);

-- A question waiting for its answer, with the members it is computed for
-- and the delivery keys of the current round. No text: the question is the
-- asker's line.
CREATE TABLE assist.room_asks (
    id      text        PRIMARY KEY,
    room    text        NOT NULL REFERENCES assist.rooms (id) ON DELETE CASCADE,
    person  text        NOT NULL,  -- who asked
    line    bigint      NOT NULL,
    members text[]      NOT NULL,
    round   integer     NOT NULL CHECK (round BETWEEN 0 AND 10),
    keys    text[]      NOT NULL,
    at      timestamptz NOT NULL,
    -- An answer of this round is kept: a later part counts only for these members.
    answered boolean    NOT NULL DEFAULT false
);
CREATE INDEX room_asks_room ON assist.room_asks (room);

CREATE FUNCTION assist.room_member(p_room text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = assist, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM assist.room_members
        WHERE room = p_room AND person = current_setting('assist.principal', true)
    );
$$;
REVOKE ALL ON FUNCTION assist.room_member(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.room_member(text) TO assist_api;

-- The first member row of a room is its creator's own: only while the room has
-- no member yet and only for its owner. Nobody else writes herself into a room.
CREATE FUNCTION assist.room_founder(p_room text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = assist, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM assist.rooms r
        WHERE r.id = p_room
          AND r.owner <> ''
          AND r.owner = current_setting('assist.principal', true)
          AND NOT EXISTS (SELECT 1 FROM assist.room_members m WHERE m.room = r.id)
    );
$$;
REVOKE ALL ON FUNCTION assist.room_founder(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.room_founder(text) TO assist_api;

-- The asker of a waiting question by one of its delivery keys, so the answer
-- can be kept in the asker's transaction; nothing else of the row.
CREATE FUNCTION assist.room_asker(p_room text, p_key text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = assist, pg_temp AS $$
    SELECT person FROM assist.room_asks WHERE room = p_room AND p_key = ANY (keys) LIMIT 1;
$$;
REVOKE ALL ON FUNCTION assist.room_asker(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.room_asker(text, text) TO assist_api;

-- The deletion run (ASS-21-A5): lines older than the period, and questions
-- that waited longer than a turn may take. Counts only.
CREATE FUNCTION assist.room_purge(p_before timestamptz) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_n integer;
BEGIN
    IF p_before IS NULL OR p_before > now() THEN
        RAISE EXCEPTION 'the period ends in the past';
    END IF;
    DELETE FROM assist.room_messages WHERE at < p_before;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    DELETE FROM assist.room_asks WHERE at < now() - interval '15 minutes';
    RETURN v_n;
END;
$$;
REVOKE ALL ON FUNCTION assist.room_purge(timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.room_purge(timestamptz) TO assist_api;

ALTER TABLE assist.rooms ENABLE ROW LEVEL SECURITY;
CREATE POLICY rooms_member ON assist.rooms
    USING (assist.room_member(id))
    WITH CHECK (owner = current_setting('assist.principal', true) OR assist.room_member(id));

ALTER TABLE assist.room_members ENABLE ROW LEVEL SECURITY;
CREATE POLICY room_members_member ON assist.room_members
    USING (assist.room_member(room))
    WITH CHECK (
        assist.room_member(room)
        OR (person = current_setting('assist.principal', true) AND assist.room_founder(room))
    );

ALTER TABLE assist.room_messages ENABLE ROW LEVEL SECURITY;
CREATE POLICY room_messages_member ON assist.room_messages
    USING (assist.room_member(room))
    WITH CHECK (assist.room_member(room));

ALTER TABLE assist.room_asks ENABLE ROW LEVEL SECURITY;
CREATE POLICY room_asks_member ON assist.room_asks
    USING (assist.room_member(room))
    WITH CHECK (assist.room_member(room));

-- UPDATE only for the room lock (SELECT … FOR UPDATE); no column is changed.
GRANT SELECT, INSERT, UPDATE, DELETE ON assist.rooms TO assist_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON assist.room_members TO assist_api;
GRANT SELECT, INSERT, DELETE ON assist.room_messages TO assist_api;
GRANT USAGE ON SEQUENCE assist.room_messages_seq_seq TO assist_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON assist.room_asks TO assist_api;

-- The erasure of a leaver (ASS-11, ADR 0042) reaches the rooms too.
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
    -- Group rooms (ADR 0054): the person's memberships, lines and waiting
    -- questions, the answers to them; a room nobody is left in goes with all
    -- its lines.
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
