-- assist-db: one role per service, row visibility per principal (AR-10),
-- append-only governance chain (SE-52, ADR 0009), sealed grants (SE-04).

CREATE SCHEMA IF NOT EXISTS assist;
REVOKE ALL ON SCHEMA assist FROM PUBLIC;

-- Memory: rows are visible only to the principal set for the transaction.
CREATE TABLE assist.memory_entries (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner       text        NOT NULL,
    content     text        NOT NULL,
    kind        text        NOT NULL CHECK (kind IN ('preference', 'fact', 'rule')),
    origin_room text        NOT NULL,
    origin_msg  text        NOT NULL,
    origin_at   timestamptz NOT NULL,
    visibility  text        NOT NULL,
    confirmed   boolean     NOT NULL DEFAULT false,
    derived     boolean     NOT NULL DEFAULT false,
    expires_at  timestamptz,
    deleted_at  timestamptz
);
ALTER TABLE assist.memory_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE assist.memory_entries FORCE ROW LEVEL SECURITY;
CREATE POLICY memory_owner ON assist.memory_entries
    USING (owner = current_setting('assist.principal', true) AND deleted_at IS NULL)
    WITH CHECK (owner = current_setting('assist.principal', true));

-- Deletion log, re-applied after a restore (FA-52).
CREATE TABLE assist.memory_deletions (
    entry_id   bigint      NOT NULL,
    owner      text        NOT NULL,
    deleted_at timestamptz NOT NULL DEFAULT now()
);

-- Mandates: versions by digest, effective version after approval (FA-71).
CREATE TABLE assist.mandates (
    name        text        NOT NULL,
    digest      text        NOT NULL,
    body        jsonb       NOT NULL,
    author      text        NOT NULL,
    proposed_at timestamptz NOT NULL DEFAULT now(),
    approved_by text,
    approved_at timestamptz,
    PRIMARY KEY (name, digest),
    CHECK (approved_by IS NULL OR approved_by <> author)
);

-- Emergency stops (FA-73).
CREATE TABLE assist.stops (
    scope    text        NOT NULL CHECK (scope IN
                 ('installation', 'channel', 'assistant', 'action', 'grant')),
    value    text        NOT NULL,
    set_by   text        NOT NULL,
    set_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (scope, value)
);

-- Sealed credentials (SE-04): readable by the gate only.
CREATE TABLE assist.sealed_grants (
    grant_id    text    PRIMARY KEY,
    person      text    NOT NULL,
    target      text    NOT NULL,
    ciphertext  bytea   NOT NULL,
    nonce       bytea   NOT NULL,
    wrapped_key bytea   NOT NULL,
    key_nonce   bytea   NOT NULL,
    key_version integer NOT NULL
);

-- Governance chain: written only through assist.gov_append.
CREATE TABLE assist.governance (
    seq      bigint      PRIMARY KEY,
    at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    action   text        NOT NULL,
    object   text        NOT NULL,
    actor    text        NOT NULL,
    detail   jsonb       NOT NULL,
    prev     bytea       NOT NULL,
    hash     bytea       NOT NULL
);

CREATE FUNCTION assist.gov_append(p_action text, p_object text, p_actor text, p_detail jsonb)
RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_prev bytea;
    v_seq  bigint;
    v_body text;
BEGIN
    IF p_action !~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$' THEN
        RAISE EXCEPTION 'invalid governance action %', p_action;
    END IF;
    IF length(p_detail::text) > 2000 THEN
        RAISE EXCEPTION 'governance detail too long: the chain holds no payload';
    END IF;
    LOCK TABLE assist.governance IN EXCLUSIVE MODE;
    SELECT seq, hash INTO v_seq, v_prev FROM assist.governance ORDER BY seq DESC LIMIT 1;
    v_seq := coalesce(v_seq + 1, 0);
    v_prev := coalesce(v_prev, '\x0000000000000000000000000000000000000000000000000000000000000000'::bytea);
    v_body := jsonb_build_object('seq', v_seq, 'action', p_action, 'object', p_object,
                                 'actor', p_actor, 'detail', p_detail)::text;
    INSERT INTO assist.governance (seq, action, object, actor, detail, prev, hash)
    VALUES (v_seq, p_action, p_object, p_actor, p_detail, v_prev,
            sha256(v_prev || convert_to(v_body, 'UTF8')));
    RETURN v_seq;
END $$;
REVOKE ALL ON FUNCTION assist.gov_append(text, text, text, jsonb) FROM PUBLIC;
