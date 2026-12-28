-- Approval of a mandate version follows the platform's four-eyes setting (ADR 0071).
--
-- The table forced a second person since 0001: `approved_by <> author`. Whether
-- the author may approve her own version is now the setting
-- `approvals.four_eyes` of the catalog, decided in code with the kit and
-- recorded in the governance chain as `selbstfreigabe`. The check carries no
-- name of its own, so it is found by its columns.
DO $$
DECLARE
    v_name text;
BEGIN
    SELECT c.conname INTO v_name
      FROM pg_constraint c
     WHERE c.conrelid = 'assist.mandates'::regclass
       AND c.contype = 'c'
       AND pg_get_constraintdef(c.oid) LIKE '%approved_by <> author%';
    IF v_name IS NOT NULL THEN
        EXECUTE format('ALTER TABLE assist.mandates DROP CONSTRAINT %I', v_name);
    END IF;
END
$$;
