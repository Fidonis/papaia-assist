-- The memory entry with rights label, purpose and expiry (ASS-06, ASS-11, ADR 0042).
--
-- The label replaces the visibility: `persoenlich`, `quelle` with the ids of
-- the sources, `raum` with its room, `oeffentlich`. The code sets it from the
-- context of the step, never the model. Every entry has a purpose from a
-- fixed list, its creation time and an expiry; the retention run deletes due
-- entries for good and logs the reason without content.
ALTER TABLE assist.memory_entries
    ADD COLUMN label       text        NOT NULL DEFAULT 'persoenlich'
        CHECK (label IN ('persoenlich', 'quelle', 'raum', 'oeffentlich')),
    ADD COLUMN label_room  text,
    ADD COLUMN source_refs jsonb       NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(source_refs) = 'array'),
    ADD COLUMN data_class  smallint    NOT NULL DEFAULT 1 CHECK (data_class BETWEEN 0 AND 3),
    ADD COLUMN purpose     text        NOT NULL DEFAULT 'personal_assistance'
        CHECK (purpose IN ('personal_assistance', 'room_collaboration')),
    ADD COLUMN created_at  timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN state       text        NOT NULL DEFAULT 'aktiv'
        CHECK (state IN ('aktiv', 'gesperrt', 'geloescht'));

-- Entries of the old model: personal, created at their origin, and at most
-- 36 months after it (KE-19). Their owners keep their person id; a channel id
-- of an older installation is rekeyed by `assist-migrate` (app.db.migrate).
-- The row rule would hide every row from this step, so it is lifted for the
-- owner inside this transaction only.
ALTER TABLE assist.memory_entries NO FORCE ROW LEVEL SECURITY;
UPDATE assist.memory_entries
   SET label = CASE WHEN visibility LIKE 'room:%' THEN 'raum' ELSE 'persoenlich' END,
       label_room = CASE WHEN visibility LIKE 'room:%' THEN substr(visibility, 6) END,
       purpose = CASE WHEN visibility LIKE 'room:%' THEN 'room_collaboration'
                      ELSE 'personal_assistance' END,
       created_at = origin_at,
       expires_at = LEAST(coalesce(expires_at, origin_at + interval '1095 days'),
                          origin_at + interval '1095 days');
ALTER TABLE assist.memory_entries FORCE ROW LEVEL SECURITY;
ALTER TABLE assist.memory_entries
    DROP COLUMN visibility,
    ALTER COLUMN expires_at SET DEFAULT now() + interval '1095 days',
    ALTER COLUMN expires_at SET NOT NULL,
    ADD CHECK (label <> 'quelle' OR jsonb_array_length(source_refs) > 0),
    ADD CHECK (label <> 'raum' OR label_room IS NOT NULL);

ALTER TABLE assist.memory_deletions
    ADD COLUMN reason text NOT NULL DEFAULT 'person'
        CHECK (reason IN ('person', 'expiry', 'leaver'));

-- Ids of the non-public sources each turn of a person showed, newest kept
-- (ids only, never content): a later entry takes its label from them.
CREATE TABLE assist.memory_source_marks (
    id     bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    person text        NOT NULL,
    room   text        NOT NULL,
    refs   jsonb       NOT NULL CHECK (jsonb_typeof(refs) = 'array'),
    at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX memory_source_marks_room ON assist.memory_source_marks (person, room, id);
ALTER TABLE assist.memory_source_marks ENABLE ROW LEVEL SECURITY;
ALTER TABLE assist.memory_source_marks FORCE ROW LEVEL SECURITY;
CREATE POLICY memory_source_marks_person ON assist.memory_source_marks
    USING (person = current_setting('assist.principal', true))
    WITH CHECK (person = current_setting('assist.principal', true));
GRANT SELECT, INSERT, DELETE ON assist.memory_source_marks TO assist_core;
GRANT USAGE ON SEQUENCE assist.memory_source_marks_id_seq TO assist_core;

-- Deactivated accounts (ASS-11-A3). Marked by the operator with the owner
-- role; the core then neither uses nor sends anything of the person and
-- erases the data after the set period. The operator also records the
-- person's channel principal (the key of the cases) and the assistant of the
-- person's own core (the key of its drafts and mutes): the erasure takes them
-- from here, never from its caller, who sets the person freely. `erased_at`
-- records the erasure, so a later run neither erases nor proves twice.
CREATE TABLE assist.person_leavers (
    person            text        PRIMARY KEY,
    deactivated_at    timestamptz NOT NULL,
    channel_principal text NOT NULL CHECK (length(channel_principal) BETWEEN 1 AND 255),
    assistant text NOT NULL CHECK (length(assistant) BETWEEN 1 AND 255),
    erased_at         timestamptz
);
GRANT SELECT ON assist.person_leavers TO assist_core;

-- Proof of an erasure: digest of the person, time, counts per table; no
-- content. The digest is meant to be linkable by the operator (the proof per
-- person they asked for); it is not anonymous. No service reads the table.
CREATE TABLE assist.erasure_proofs (
    subject_ref text        NOT NULL,
    reason      text        NOT NULL CHECK (reason IN ('leaver')),
    at          timestamptz NOT NULL,
    counts      jsonb       NOT NULL
);

CREATE FUNCTION assist.person_deactivate(
    p_person text, p_at timestamptz, p_channel text, p_assistant text
) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
    INSERT INTO assist.person_leavers (person, deactivated_at, channel_principal, assistant)
    VALUES (p_person, p_at, p_channel, p_assistant)
    ON CONFLICT (person) DO NOTHING;
$$;
REVOKE ALL ON FUNCTION assist.person_deactivate(text, timestamptz, text, text) FROM PUBLIC;

-- Due entries of the person set for the transaction: gone from the table,
-- the deletion log names id, owner and reason "expiry". The caller's clock
-- (a test clock) may run late, never ahead of the database.
CREATE FUNCTION assist.memory_expire(p_now timestamptz, p_max_days integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_owner text := current_setting('assist.principal', true);
    v_now timestamptz := LEAST(p_now, now());
    v_count integer;
BEGIN
    IF v_owner IS NULL OR v_owner = '' THEN
        RAISE EXCEPTION 'assist.principal is not set';
    END IF;
    IF p_max_days IS NULL OR p_max_days NOT BETWEEN 1 AND 1095 THEN
        RAISE EXCEPTION 'memory lives 1 to 1095 days';
    END IF;
    WITH due AS (
        DELETE FROM assist.memory_entries
         WHERE owner = v_owner
           AND LEAST(expires_at, created_at + make_interval(days => p_max_days)) <= v_now
        RETURNING id
    )
    INSERT INTO assist.memory_deletions (entry_id, owner, reason)
    SELECT id, v_owner, 'expiry' FROM due;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END $$;
REVOKE ALL ON FUNCTION assist.memory_expire(timestamptz, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.memory_expire(timestamptz, integer) TO assist_core;

-- Erasure of a deactivated person set for the transaction, once the period
-- has passed by the database's clock: every table of the person, then one
-- proof with a count per table, zeros included. Cases, drafts and mutes go
-- by the channel principal and assistant the operator recorded for the
-- leaver. Returns NULL for a person erased before; nothing is written then.
CREATE FUNCTION assist.person_erase(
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
