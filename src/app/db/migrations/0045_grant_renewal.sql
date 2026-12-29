-- Renewal of standing grants whose token is good for one use (ADR 0039).
--
-- The core's realm revokes an offline token with its first use, so every renewal has
-- to store the next one in its place. The gate may change the sealed token of a
-- registry grant, nothing else: neither its person nor its end (`expires_at`).
GRANT UPDATE (ciphertext, nonce, wrapped_key, key_nonce, key_version)
    ON assist.sealed_grants TO assist_gate;
