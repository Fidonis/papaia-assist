-- Reminders by time and the due service assist-timer (F-ASS-12, F-ASS-14,
-- d&a 2.7, ADR 0041).
--
-- A reminder is a row of its owner: the same row rule as the memory. The due
-- service has its own role and sees of a job only id, kind and due time; it
-- reads no text, no owner and no reminder id (ASS-14-A5). assist-api loads the
-- owner from the job, the reminder under that owner, and keeps every delivery
-- once by its key (reminder, due time, attempt).
CREATE TABLE assist.reminders (
    id         uuid        PRIMARY KEY,
    owner      text        NOT NULL,
    text       text        NOT NULL CHECK (length(text) BETWEEN 1 AND 500),
    trigger    text        NOT NULL DEFAULT 'zeit' CHECK (trigger IN ('zeit', 'anlass')),
    due_at     timestamptz NOT NULL,
    tz         text        NOT NULL,
    recurrence text        NOT NULL DEFAULT 'none'
               CHECK (recurrence IN ('none', 'daily', 'weekdays', 'weekly', 'monthly')),
    state      text        NOT NULL DEFAULT 'geplant' CHECK (state IN
               ('geplant', 'faellig', 'zugestellt', 'bestaetigt', 'verschoben', 'abgesagt',
                'verfallen', 'angehalten')),
    created_at timestamptz NOT NULL DEFAULT now(),
    changed_at timestamptz NOT NULL DEFAULT now(),
    version    integer     NOT NULL DEFAULT 1
);
CREATE INDEX reminders_owner_state ON assist.reminders (owner, state);
ALTER TABLE assist.reminders ENABLE ROW LEVEL SECURITY;
ALTER TABLE assist.reminders FORCE ROW LEVEL SECURITY;
CREATE POLICY reminders_person ON assist.reminders
    USING (owner = current_setting('assist.principal', true))
    WITH CHECK (owner = current_setting('assist.principal', true));

CREATE TABLE assist.timer_jobs (
    job_id      uuid        PRIMARY KEY,
    reminder_id uuid        NOT NULL REFERENCES assist.reminders (id) ON DELETE CASCADE,
    owner       text        NOT NULL,
    kind        text        NOT NULL CHECK (kind IN ('due', 'fallback', 'occasion_check', 'retention')),
    due_at      timestamptz NOT NULL,
    fired_at    timestamptz
);
CREATE INDEX timer_jobs_open ON assist.timer_jobs (due_at) WHERE fired_at IS NULL;

CREATE TABLE assist.reminder_deliveries (
    reminder_id     uuid        NOT NULL REFERENCES assist.reminders (id) ON DELETE CASCADE,
    due_at          timestamptz NOT NULL,
    attempt         integer     NOT NULL,
    channel         text        NOT NULL,
    idempotency_key text        NOT NULL UNIQUE,
    status          text        NOT NULL,
    late            boolean     NOT NULL,
    at              timestamptz NOT NULL DEFAULT now()
);

-- Webhook ids of due events, 24 hours, so that a restart of assist-api does
-- not forget them.
CREATE TABLE assist.inlet_seen (
    webhook_id text        PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now()
);

GRANT USAGE ON SCHEMA assist TO assist_timer;
GRANT SELECT (job_id, kind, due_at, fired_at), UPDATE (fired_at)
    ON assist.timer_jobs TO assist_timer;
GRANT SELECT, INSERT, UPDATE ON assist.reminders TO assist_api;
GRANT SELECT, INSERT ON assist.timer_jobs TO assist_api;
GRANT SELECT, INSERT ON assist.reminder_deliveries TO assist_api;
GRANT SELECT, INSERT, DELETE ON assist.inlet_seen TO assist_api;

-- The stop of one person (F-ASS-29, ASS-34-A4): assist-api holds the reminders
-- of that person while it is set.
ALTER TABLE assist.stops DROP CONSTRAINT stops_scope_check;
ALTER TABLE assist.stops ADD CONSTRAINT stops_scope_check CHECK (scope IN
    ('installation', 'channel', 'assistant', 'action', 'grant', 'person'));
