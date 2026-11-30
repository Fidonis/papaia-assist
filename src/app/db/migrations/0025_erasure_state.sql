-- Position of the erasure journal applied to this database (ASS-19, RE-06, ADR 0048).
--
-- The row lies in the database, so it comes back with a restored backup: the
-- module action `erasure-replay` applies every journal line after it and
-- stores the new position after each line. Only the owner role of
-- `assist-migrate`, which runs the action, reads and writes it.
CREATE TABLE assist.erasure_state (
    module      text   PRIMARY KEY CHECK (module = 'assist'),
    applied_seq bigint NOT NULL CHECK (applied_seq >= 0)
);
