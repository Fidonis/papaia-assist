REVOKE EXECUTE ON FUNCTION assist.gov_append(text, text, text, jsonb)
    FROM assist_api, assist_gate, assist_core;
REVOKE ALL ON ALL TABLES IN SCHEMA assist FROM assist_api, assist_core, assist_gate;
REVOKE USAGE ON SCHEMA assist FROM assist_api, assist_core, assist_gate;
