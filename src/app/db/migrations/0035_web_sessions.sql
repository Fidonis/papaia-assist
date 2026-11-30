-- Sessions of the pages on the server (ASS-03, F-ASS-02.1, SE-56; ADR 0061).
--
-- The browser holds a random id of 256 bits; this table holds its digest, the
-- digests of the person and of the identity provider's session, and the tokens
-- sealed by assist-api with a key that lives only in its memory. No column
-- holds a token or the person in clear. Only assist-api reads and writes it;
-- a row ends with its session (sign-out, the provider's logout, a refused
-- refresh, its end of life) and is deleted then.
CREATE TABLE assist.web_sessions (
    id_hash     text        PRIMARY KEY CHECK (id_hash ~ '^[0-9a-f]{64}$'),
    person_ref  text        NOT NULL CHECK (person_ref ~ '^[0-9a-f]{64}$'),
    sid_ref     text        NOT NULL DEFAULT '' CHECK (sid_ref = '' OR sid_ref ~ '^[0-9a-f]{64}$'),
    ciphertext  bytea       NOT NULL,
    nonce       bytea       NOT NULL,
    wrapped_key bytea       NOT NULL,
    key_nonce   bytea       NOT NULL,
    key_version integer     NOT NULL CHECK (key_version >= 1),
    refresh_at  timestamptz NOT NULL,
    expires_at  timestamptz NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX web_sessions_person ON assist.web_sessions (person_ref);
CREATE INDEX web_sessions_sid ON assist.web_sessions (sid_ref) WHERE sid_ref <> '';
CREATE INDEX web_sessions_expiry ON assist.web_sessions (expires_at);
GRANT SELECT, INSERT, DELETE ON assist.web_sessions TO assist_api;
