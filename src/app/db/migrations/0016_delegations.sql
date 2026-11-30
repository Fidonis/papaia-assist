-- Delegations held by assist-gate (sicherheit 1.10, ADR 0039).
--
-- One row per grant of a person at the client assist-gate with its declared
-- purposes. The offline token is sealed; the associated data binds id, person
-- and the sorted purposes, so widening `purposes` here makes the row unusable.
-- A revocation removes the sealed token and sets `revoked_at`. The sealing
-- key never lies in this database. Only assist-gate reads and writes; the
-- export of a person names the rows without the sealed columns.
CREATE TABLE assist.delegations (
    id               text        PRIMARY KEY,
    person           text        NOT NULL,
    client_id        text        NOT NULL DEFAULT 'assist-gate',
    purposes         text[]      NOT NULL CHECK (cardinality(purposes) > 0),
    ciphertext       bytea,
    nonce            bytea,
    wrapped_key      bytea,
    key_nonce        bytea,
    key_version      integer,
    granted_at       timestamptz NOT NULL,
    last_redeemed_at timestamptz,
    expires_at       timestamptz NOT NULL,
    revoked_at       timestamptz,
    CHECK (purposes <@ ARRAY['assist.event', 'assist.tools', 'assist.room-check']),
    CHECK ((revoked_at IS NULL) = (ciphertext IS NOT NULL))
);
CREATE INDEX delegations_person ON assist.delegations (person) WHERE revoked_at IS NULL;

GRANT SELECT, INSERT, UPDATE ON assist.delegations TO assist_gate;
