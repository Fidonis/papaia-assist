-- Back to a chat that neither corrects an entry nor clears the source references.
REVOKE SELECT (person, room), DELETE ON assist.memory_source_marks FROM assist_api;
REVOKE EXECUTE ON FUNCTION assist.memory_correct(bigint, text, text) FROM assist_core;
