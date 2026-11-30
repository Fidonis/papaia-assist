-- Rooms in which someone silenced the assistant (FA-03). Kept across restarts:
-- the introduction promises the mute, so a restart must not lift it. Holds
-- room identifiers only, no content and no person (DS-08: nothing to export).
CREATE TABLE assist.room_mutes (
    assistant text        NOT NULL,
    instance  text        NOT NULL,
    room      text        NOT NULL,
    set_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (assistant, instance, room)
);

GRANT SELECT, INSERT, DELETE ON assist.room_mutes TO assist_core;
