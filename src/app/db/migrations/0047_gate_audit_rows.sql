-- assist-gate appends its audit rows to the outbox of the module (ADR 0051): a
-- delegation redeemed or lost, a release of a tool, a confirmed call. As the
-- other services it appends only; assist-api alone reads and deletes.
GRANT SELECT (id, last_source_seq), UPDATE (last_source_seq)
    ON assist.audit_outbox_state TO assist_gate;
GRANT INSERT ON assist.audit_outbox TO assist_gate;
