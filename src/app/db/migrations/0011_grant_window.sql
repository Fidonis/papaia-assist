-- A grant may end by itself (ADR 0027): under the profile kritis the gate keeps
-- a person's approval only for a window, not as a standing grant.
ALTER TABLE assist.sealed_grants ADD COLUMN expires_at timestamptz;
