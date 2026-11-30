-- One role per service with the narrowest privileges (AR-08, AR-10).
-- assist_reader has no privilege at all: it never touches the database.
GRANT USAGE ON SCHEMA assist TO assist_api, assist_core, assist_gate;

GRANT SELECT, INSERT, UPDATE ON assist.memory_entries TO assist_core;
GRANT INSERT ON assist.memory_deletions TO assist_core;

GRANT SELECT, INSERT, UPDATE (approved_by, approved_at) ON assist.mandates TO assist_api;
GRANT SELECT ON assist.mandates TO assist_core, assist_gate;

GRANT SELECT, INSERT, DELETE ON assist.stops TO assist_api;
GRANT SELECT ON assist.stops TO assist_gate, assist_core;

GRANT SELECT, INSERT, DELETE ON assist.sealed_grants TO assist_gate;

GRANT SELECT ON assist.governance TO assist_api;
GRANT EXECUTE ON FUNCTION assist.gov_append(text, text, text, jsonb)
    TO assist_api, assist_gate, assist_core;
