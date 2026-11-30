-- The tally of rights checks per group room over a sliding minute (ASS-22-A11).
--
-- assist-gate writes one row per question that checks members of a room:
-- the room key (channel instance and room id, or a digest of both), the
-- time in seconds since the epoch and the number of `check_access` calls.
-- Every worker of the gate counts here, never in its own memory; the
-- advisory lock per room keeps two questions at once from both passing.
-- No person, no resource, no token. Rows older than the minute are
-- deleted by the gate on its next count.
CREATE TABLE assist.room_checks (
    room  text             NOT NULL CHECK (room ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    at    double precision NOT NULL,
    calls integer          NOT NULL CHECK (calls BETWEEN 1 AND 10000)
);
CREATE INDEX room_checks_room_at ON assist.room_checks (room, at);
CREATE INDEX room_checks_at ON assist.room_checks (at);

GRANT SELECT, INSERT, DELETE ON assist.room_checks TO assist_gate;
