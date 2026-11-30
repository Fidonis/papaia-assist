-- Back to the visibility of the entry; source entries become personal again.
DROP FUNCTION assist.person_erase(timestamptz, integer);
DROP FUNCTION assist.memory_expire(timestamptz, integer);
DROP FUNCTION assist.person_deactivate(text, timestamptz, text, text);
DROP TABLE assist.erasure_proofs;
DROP TABLE assist.person_leavers;
DROP TABLE assist.memory_source_marks;
ALTER TABLE assist.memory_deletions DROP COLUMN reason;

ALTER TABLE assist.memory_entries ADD COLUMN visibility text;
ALTER TABLE assist.memory_entries NO FORCE ROW LEVEL SECURITY;
UPDATE assist.memory_entries
   SET visibility = CASE WHEN label = 'raum' THEN 'room:' || label_room ELSE 'person:' || owner END;
ALTER TABLE assist.memory_entries FORCE ROW LEVEL SECURITY;
ALTER TABLE assist.memory_entries
    ALTER COLUMN visibility SET NOT NULL,
    ALTER COLUMN expires_at DROP NOT NULL,
    ALTER COLUMN expires_at DROP DEFAULT,
    DROP COLUMN state,
    DROP COLUMN created_at,
    DROP COLUMN purpose,
    DROP COLUMN data_class,
    DROP COLUMN source_refs,
    DROP COLUMN label_room,
    DROP COLUMN label;
