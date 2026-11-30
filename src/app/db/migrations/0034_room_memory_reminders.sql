-- Room memory and room reminders (F-ASS-21, F-ASS-16; ASS-26, ASS-27; ADR 0058).
--
-- Both belong to the room: the same row rule as the room's lines, rows only
-- while the person set in `assist.principal` is a member (`assist.room_member`,
-- migration 0030). Only assist-api reads and writes them.
CREATE TABLE assist.room_memory (
    id         text        PRIMARY KEY CHECK (id ~ '^[0-9a-f]{32}$'),
    room       text        NOT NULL REFERENCES assist.rooms (id) ON DELETE CASCADE,
    body       text        NOT NULL CHECK (char_length(body) BETWEEN 1 AND 2000),
    -- Sources by reference only, never their content or title.
    refs       jsonb       NOT NULL DEFAULT '[]'::jsonb
               CHECK (jsonb_typeof(refs) = 'array' AND jsonb_array_length(refs) <= 3),
    -- Evidence: the line it came from (0: written by hand), time and creator.
    origin_seq bigint      NOT NULL DEFAULT 0 CHECK (origin_seq >= 0),
    created_by text        NOT NULL,
    created_at timestamptz NOT NULL,
    changed_by text        NOT NULL DEFAULT '',
    changed_at timestamptz,
    version    integer     NOT NULL DEFAULT 1 CHECK (version >= 1)
);
CREATE INDEX room_memory_room ON assist.room_memory (room, created_at DESC);

CREATE TABLE assist.room_reminders (
    id         uuid        PRIMARY KEY,
    room       text        NOT NULL REFERENCES assist.rooms (id) ON DELETE CASCADE,
    body       text        NOT NULL CHECK (char_length(body) BETWEEN 1 AND 500),
    refs       jsonb       NOT NULL DEFAULT '[]'::jsonb
               CHECK (jsonb_typeof(refs) = 'array' AND jsonb_array_length(refs) <= 3),
    due_at     timestamptz NOT NULL,
    tz         text        NOT NULL CHECK (char_length(tz) BETWEEN 1 AND 64),
    state      text        NOT NULL DEFAULT 'geplant'
               CHECK (state IN ('geplant', 'zugestellt', 'abgesagt')),
    created_by text        NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    changed_by text        NOT NULL DEFAULT '',
    changed_at timestamptz
);
CREATE INDEX room_reminders_room ON assist.room_reminders (room, due_at);

-- A notice by mail goes out once per key, even when recording it fails after.
-- The key is a digest: it names neither the reminder nor the person.
CREATE TABLE assist.room_mail_claims (
    key text        PRIMARY KEY CHECK (key ~ '^[0-9a-f]{64}$'),
    at  timestamptz NOT NULL DEFAULT now()
);

-- Rows only for members (`assist.room_member`). A row is created only in the
-- name of the person of the transaction, and a change names her; the evidence
-- (room, creator, time, line of origin, sources) is never rewritten: assist-api
-- may update the changeable columns only.
ALTER TABLE assist.room_memory ENABLE ROW LEVEL SECURITY;
CREATE POLICY room_memory_read ON assist.room_memory FOR SELECT
    USING (assist.room_member(room));
CREATE POLICY room_memory_add ON assist.room_memory FOR INSERT
    WITH CHECK (assist.room_member(room)
                AND created_by = current_setting('assist.principal', true));
CREATE POLICY room_memory_change ON assist.room_memory FOR UPDATE
    USING (assist.room_member(room))
    WITH CHECK (assist.room_member(room)
                AND changed_by = current_setting('assist.principal', true));
CREATE POLICY room_memory_remove ON assist.room_memory FOR DELETE
    USING (assist.room_member(room));

ALTER TABLE assist.room_reminders ENABLE ROW LEVEL SECURITY;
CREATE POLICY room_reminders_read ON assist.room_reminders FOR SELECT
    USING (assist.room_member(room));
CREATE POLICY room_reminders_add ON assist.room_reminders FOR INSERT
    WITH CHECK (assist.room_member(room)
                AND created_by = current_setting('assist.principal', true));
CREATE POLICY room_reminders_change ON assist.room_reminders FOR UPDATE
    USING (assist.room_member(room))
    WITH CHECK (assist.room_member(room)
                AND changed_by = current_setting('assist.principal', true));

GRANT SELECT, INSERT, DELETE ON assist.room_memory TO assist_api;
GRANT UPDATE (body, changed_by, changed_at, version) ON assist.room_memory TO assist_api;
GRANT SELECT, INSERT ON assist.room_reminders TO assist_api;
GRANT UPDATE (state, changed_by, changed_at) ON assist.room_reminders TO assist_api;
-- A claim is freed again when the relay refused the mail.
GRANT SELECT, INSERT, DELETE ON assist.room_mail_claims TO assist_api;

-- The due service fires a room reminder and a member's waiting notice like any
-- job: it sees id, kind and due time only (ASS-14-A5). The job names the room
-- reminder and, for a notice, the member; the due service reads neither.
ALTER TABLE assist.timer_jobs
    ADD COLUMN room_reminder uuid REFERENCES assist.room_reminders (id) ON DELETE CASCADE,
    ADD COLUMN person text;
ALTER TABLE assist.timer_jobs DROP CONSTRAINT timer_jobs_kind_check;
ALTER TABLE assist.timer_jobs ADD CONSTRAINT timer_jobs_kind_check CHECK (kind IN
    ('due', 'fallback', 'occasion_check', 'retention', 'room_due', 'room_notice'));
ALTER TABLE assist.timer_jobs DROP CONSTRAINT timer_jobs_target;
ALTER TABLE assist.timer_jobs ADD CONSTRAINT timer_jobs_target CHECK (
    (kind = 'retention' AND reminder_id IS NULL AND retires IS NOT NULL AND room_reminder IS NULL)
    OR (kind IN ('room_due', 'room_notice') AND reminder_id IS NULL AND retires IS NULL
        AND room_reminder IS NOT NULL AND (person IS NOT NULL) = (kind = 'room_notice'))
    OR (kind NOT IN ('retention', 'room_due', 'room_notice') AND reminder_id IS NOT NULL
        AND retires IS NULL AND room_reminder IS NULL));
CREATE INDEX timer_jobs_room_reminder ON assist.timer_jobs (room_reminder) WHERE fired_at IS NULL;

-- What a due room job stands for, read past the room's row rule: the job has no
-- person of its own, and membership is read now (ASS-27). Only an unfired job.
CREATE FUNCTION assist.room_job(p_job uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = assist, pg_temp AS $$
    SELECT jsonb_build_object(
        'kind', j.kind,
        'person', coalesce(j.person, ''),
        'id', r.id,
        'room', r.room,
        'body', r.body,
        'refs', r.refs,
        'due_at', extract(epoch FROM r.due_at)::bigint,
        'tz', r.tz,
        'state', r.state,
        'created_by', r.created_by,
        'room_name', o.name,
        'members', coalesce((SELECT jsonb_agg(m.person ORDER BY m.person)
                               FROM assist.room_members m WHERE m.room = r.room), '[]'::jsonb))
      FROM assist.timer_jobs j
      JOIN assist.room_reminders r ON r.id = j.room_reminder
      JOIN assist.rooms o ON o.id = r.room
     WHERE j.job_id = p_job AND j.fired_at IS NULL AND j.kind IN ('room_due', 'room_notice');
$$;
REVOKE ALL ON FUNCTION assist.room_job(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.room_job(uuid) TO assist_api;

-- The reminder was delivered: its state and its due job; nothing else.
CREATE FUNCTION assist.room_job_done(p_job uuid, p_at timestamptz) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
    UPDATE assist.room_reminders r SET state = 'zugestellt', changed_at = p_at
      FROM assist.timer_jobs j
     WHERE j.job_id = p_job AND j.room_reminder = r.id AND j.kind = 'room_due'
       AND r.state = 'geplant';
    UPDATE assist.timer_jobs SET fired_at = p_at WHERE job_id = p_job AND kind = 'room_due';
$$;
REVOKE ALL ON FUNCTION assist.room_job_done(uuid, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.room_job_done(uuid, timestamptz) TO assist_api;

-- A member's notice waits for the end of her quiet hours: one job, only for a
-- member of the room now and only while the reminder is not cancelled.
CREATE FUNCTION assist.room_notice_later(p_job uuid, p_person text, p_at timestamptz)
RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
    INSERT INTO assist.timer_jobs (job_id, room_reminder, owner, person, kind, due_at)
    SELECT gen_random_uuid(), r.id, p_person, p_person, 'room_notice', p_at
      FROM assist.timer_jobs j
      JOIN assist.room_reminders r ON r.id = j.room_reminder
     WHERE j.job_id = p_job AND r.state <> 'abgesagt'
       AND EXISTS (SELECT 1 FROM assist.room_members m
                    WHERE m.room = r.room AND m.person = p_person);
$$;
REVOKE ALL ON FUNCTION assist.room_notice_later(uuid, text, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.room_notice_later(uuid, text, timestamptz) TO assist_api;

-- Information and export (DS-08) name the rows a person created or changed in a
-- room (room memory, room reminders) and the answers to her questions in a room,
-- besides the columns named since migration 0014.
CREATE OR REPLACE FUNCTION assist.export_person(p_person text) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_out   jsonb := '{}'::jsonb;
    v_rows  jsonb;
    v_table text;
    v_cols  text[];
    v_where text;
BEGIN
    FOR v_table, v_cols IN
        SELECT c.table_name, array_agg(c.column_name::text ORDER BY c.column_name)
          FROM information_schema.columns c
          JOIN information_schema.tables t
            ON t.table_schema = c.table_schema AND t.table_name = c.table_name
         WHERE c.table_schema = 'assist' AND t.table_type = 'BASE TABLE'
           AND c.column_name IN ('owner', 'person', 'author', 'approved_by', 'set_by',
                                 'revoked_by', 'actor', 'object', 'principal', 'deputy',
                                 'delegator', 'released_by', 'decided_by',
                                 'created_by', 'changed_by', 'asked_by')
         GROUP BY c.table_name
         ORDER BY c.table_name
    LOOP
        SELECT string_agg(format('%I = $1', col), ' OR ') INTO v_where FROM unnest(v_cols) col;
        EXECUTE format(
            'SELECT coalesce(jsonb_agg(to_jsonb(x) - %L - %L - %L - %L), ''[]''::jsonb)'
            ' FROM assist.%I x WHERE %s',
            'ciphertext', 'nonce', 'wrapped_key', 'key_nonce', v_table, v_where)
          INTO v_rows USING p_person;
        v_out := v_out || jsonb_build_object(v_table, v_rows);
    END LOOP;
    RETURN jsonb_build_object('person', p_person, 'tables', v_out);
END;
$$;

-- The erasure of a leaver (ASS-11, ADR 0042) reaches room memory and room reminders.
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
    -- Room memory and room reminders (ADR 0058): the person's own entries and
    -- reminders go with her; where she only changed an entry, her name goes.
    DELETE FROM assist.room_memory WHERE created_by = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('room_memory', v_n);
    UPDATE assist.room_memory SET changed_by = '' WHERE changed_by = v_person;
    DELETE FROM assist.room_reminders WHERE created_by = v_person;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    v_counts := v_counts || jsonb_build_object('room_reminders', v_n);
    UPDATE assist.room_reminders SET changed_by = '' WHERE changed_by = v_person;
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
