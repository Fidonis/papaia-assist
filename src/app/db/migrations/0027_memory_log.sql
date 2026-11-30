-- The person's log of memory operations, the audit outbox of the module and
-- no silent insight for the administration (ASS-10, PLT-19, GV-01; ADR 0051).
--
-- Every operation on a memory entry writes one line into the person's log and
-- one `papaia.audit/1` row into the outbox, in the transaction of the
-- operation. Neither holds content. The log has the row rule of every table
-- of a person: a service sees only the lines of the person set for its
-- transaction, the administration none.
CREATE TABLE assist.memory_log (
    id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    person         text        NOT NULL,
    at             timestamptz NOT NULL DEFAULT now(),
    operation      text        NOT NULL
        CHECK (operation IN ('created', 'used', 'changed', 'exported', 'deleted', 'refused')),
    entry          text        NOT NULL CHECK (entry ~ '^(\*|[0-9]{1,18})$'),
    count          integer     NOT NULL DEFAULT 1 CHECK (count >= 0),
    role           text        CHECK (role IN ('assist-admin', 'assist-member', 'none')),
    operation_id   text        NOT NULL CHECK (operation_id ~ '^op-[0-9a-f]{16}$'),
    correlation_id text        NOT NULL CHECK (correlation_id ~ '^[A-Za-z0-9-]{1,64}$'),
    CHECK ((operation = 'refused') = (role IS NOT NULL))
);
CREATE INDEX memory_log_person ON assist.memory_log (person, id);
ALTER TABLE assist.memory_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE assist.memory_log FORCE ROW LEVEL SECURITY;
CREATE POLICY memory_log_person ON assist.memory_log
    USING (person = current_setting('assist.principal', true))
    WITH CHECK (person = current_setting('assist.principal', true));
-- Append only: no service changes or deletes a line; the erasure of a leaver
-- removes them (person_erase below).
GRANT SELECT, INSERT ON assist.memory_log TO assist_api;
GRANT INSERT ON assist.memory_log TO assist_core;

-- Which person owns which entry id, kept in step by a trigger. The row rule
-- of the entries hides another person's entry even from the functions of the
-- owner role; a refused attempt still has to reach the log of the person
-- whose id was named. No service has any right on this table.
CREATE TABLE assist.memory_entry_owners (
    entry_id bigint PRIMARY KEY,
    owner    text   NOT NULL
);
REVOKE ALL ON assist.memory_entry_owners FROM PUBLIC;

CREATE FUNCTION assist.memory_entry_owner_keep() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO assist.memory_entry_owners (entry_id, owner) VALUES (NEW.id, NEW.owner);
    ELSIF TG_OP = 'DELETE' THEN
        DELETE FROM assist.memory_entry_owners WHERE entry_id = OLD.id;
    ELSE
        UPDATE assist.memory_entry_owners SET owner = NEW.owner WHERE entry_id = NEW.id;
    END IF;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION assist.memory_entry_owner_keep() FROM PUBLIC;
CREATE TRIGGER memory_entry_owner AFTER INSERT OR DELETE OR UPDATE OF owner
    ON assist.memory_entries FOR EACH ROW EXECUTE FUNCTION assist.memory_entry_owner_keep();

-- The entries stored before this step. The row rule would hide every row, so
-- it is lifted for the owner inside this transaction only.
ALTER TABLE assist.memory_entries NO FORCE ROW LEVEL SECURITY;
INSERT INTO assist.memory_entry_owners (entry_id, owner)
SELECT id, owner FROM assist.memory_entries;
ALTER TABLE assist.memory_entries FORCE ROW LEVEL SECURITY;

-- Someone named an entry id that is not theirs (ASS-10-A2). If the entry
-- exists and belongs to another person, her log gets the attempt with the
-- role of the caller. The caller learns nothing: the function returns
-- nothing and answers the same for a foreign and a missing id.
CREATE FUNCTION assist.memory_refused(
    p_entry text, p_role text, p_operation_id text, p_correlation_id text
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_caller text := current_setting('assist.principal', true);
    v_owner  text;
BEGIN
    IF v_caller IS NULL OR v_caller = '' THEN
        RAISE EXCEPTION 'assist.principal is not set';
    END IF;
    IF p_entry IS NULL OR p_entry !~ '^[0-9]{1,18}$' THEN
        RETURN;
    END IF;
    SELECT owner INTO v_owner FROM assist.memory_entry_owners WHERE entry_id = p_entry::bigint;
    IF v_owner IS NULL OR v_owner = v_caller THEN
        RETURN;
    END IF;
    PERFORM set_config('assist.principal', v_owner, true);
    INSERT INTO assist.memory_log (person, operation, entry, count, role, operation_id,
                                   correlation_id)
    VALUES (v_owner, 'refused', p_entry, 0, p_role, p_operation_id, p_correlation_id);
    PERFORM set_config('assist.principal', v_caller, true);
END $$;
REVOKE ALL ON FUNCTION assist.memory_refused(text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.memory_refused(text, text, text, text) TO assist_api;

-- The outbox of the kit's audit writer (`outbox_ddl("postgres")`, GV-01):
-- the services append, assist-api delivers to papaia-audit and deletes a row
-- only after it was acknowledged. No service changes a row.
CREATE TABLE assist.audit_outbox_state (
    id              smallint PRIMARY KEY CHECK (id = 1),
    last_source_seq bigint   NOT NULL CHECK (last_source_seq >= 0)
);
INSERT INTO assist.audit_outbox_state (id, last_source_seq) VALUES (1, 0)
    ON CONFLICT (id) DO NOTHING;
CREATE TABLE assist.audit_outbox (
    source_seq bigint PRIMARY KEY CHECK (source_seq >= 1),
    created_at text   NOT NULL,
    body       text   NOT NULL
);
GRANT SELECT (id, last_source_seq), UPDATE (last_source_seq)
    ON assist.audit_outbox_state TO assist_api, assist_core;
GRANT INSERT ON assist.audit_outbox TO assist_api, assist_core;
GRANT SELECT, DELETE ON assist.audit_outbox TO assist_api;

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
