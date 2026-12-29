-- Back to a gate whose audit rows are in its container log only.
REVOKE INSERT ON assist.audit_outbox FROM assist_gate;
REVOKE SELECT (id, last_source_seq), UPDATE (last_source_seq)
    ON assist.audit_outbox_state FROM assist_gate;
