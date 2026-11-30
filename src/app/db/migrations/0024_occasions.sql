-- Reminders on an occasion in the archive (F-ASS-13, d&a 2.8, ADR 0047).
--
-- A rule is a reminder with trigger `anlass` and one row here: the catalog
-- id of the archive's tool server, the fixed reading operation, the condition
-- by ids, once or every time, and the watermark of the last check. Which
-- documents a rule has shown is kept by id and change marker only, never with
-- a title or content; a recurring rule shows at most one line per document.
-- Both tables are rows of their owner, under the same row rule as the
-- reminders. The due service reads neither.
CREATE TABLE assist.occasions (
    reminder_id uuid        PRIMARY KEY REFERENCES assist.reminders (id) ON DELETE CASCADE,
    owner       text        NOT NULL,
    integration text        NOT NULL CHECK (integration ~ '^[a-z0-9][a-z0-9._-]{0,62}$'),
    operation   text        NOT NULL CHECK (operation = 'search_documents'),
    condition   jsonb       NOT NULL CHECK (jsonb_typeof(condition) = 'object'),
    mode        text        NOT NULL CHECK (mode IN ('einmalig', 'wiederkehrend')),
    watermark   timestamptz NOT NULL
);
ALTER TABLE assist.occasions ENABLE ROW LEVEL SECURITY;
ALTER TABLE assist.occasions FORCE ROW LEVEL SECURITY;
CREATE POLICY occasions_person ON assist.occasions
    USING (owner = current_setting('assist.principal', true))
    WITH CHECK (owner = current_setting('assist.principal', true));

CREATE TABLE assist.occasion_seen (
    reminder_id    uuid        NOT NULL REFERENCES assist.reminders (id) ON DELETE CASCADE,
    owner          text        NOT NULL,
    resource_id    text        NOT NULL CHECK (resource_id ~ '^[1-9][0-9]{0,9}$'),
    version_marker text        NOT NULL CHECK (length(version_marker) BETWEEN 1 AND 64),
    at             timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (reminder_id, resource_id)
);
ALTER TABLE assist.occasion_seen ENABLE ROW LEVEL SECURITY;
ALTER TABLE assist.occasion_seen FORCE ROW LEVEL SECURITY;
CREATE POLICY occasion_seen_person ON assist.occasion_seen
    USING (owner = current_setting('assist.principal', true))
    WITH CHECK (owner = current_setting('assist.principal', true));

GRANT SELECT, INSERT, UPDATE ON assist.occasions TO assist_api;
GRANT SELECT, INSERT ON assist.occasion_seen TO assist_api;

-- The erasure of a leaver (ADR 0042) empties both tables too, with a count each.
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
