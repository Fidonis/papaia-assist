-- A step back lifts every mute: refused while one is set.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM assist.room_mutes) THEN
        RAISE EXCEPTION 'rooms are muted; step back below 0008 refused';
    END IF;
END $$;
DROP TABLE assist.room_mutes;
