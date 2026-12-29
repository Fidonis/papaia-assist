-- Back to registry grants whose token is never replaced.
REVOKE UPDATE (ciphertext, nonce, wrapped_key, key_nonce, key_version)
    ON assist.sealed_grants FROM assist_gate;
