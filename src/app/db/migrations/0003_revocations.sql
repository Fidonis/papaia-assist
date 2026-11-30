-- Revocation of standing grants (SE-03, NF-07).
-- assist-api records the person's revocation; assist-gate reads it before every
-- use and removes the sealed row. assist-api sees the grants of a person, never
-- the sealed credential.
CREATE TABLE assist.grant_revocations (
    grant_id   text        PRIMARY KEY,
    person     text        NOT NULL,
    revoked_by text        NOT NULL,
    revoked_at timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT ON assist.grant_revocations TO assist_api;
GRANT SELECT ON assist.grant_revocations TO assist_gate;
GRANT SELECT (grant_id, person, target) ON assist.sealed_grants TO assist_api;
