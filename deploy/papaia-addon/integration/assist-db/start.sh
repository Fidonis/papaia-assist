#!/bin/sh
# Starts the database of papaia Assist. Without the platform PKI (ASSIST_DB_TLS
# empty) the image's entrypoint runs unchanged. With it, the server speaks
# TLS 1.3 only, with the certificate of <PAPAIA_PKI_DIR>/papaia-assist/assist-db,
# and accepts network connections over TLS only (pg_hba-tls.conf). A missing
# file stops the start: the services verify the server (verify-full) and would
# not connect anyway.
set -eu

TLS=/etc/papaia-assist/tls

if [ -z "${ASSIST_DB_TLS:-}" ]; then
    exec docker-entrypoint.sh postgres
fi

for f in ca.crt tls.crt tls.key; do
    if [ ! -r "$TLS/$f" ]; then
        echo "assist-db: $TLS/$f missing or unreadable; the platform PKI is incomplete" >&2
        exit 1
    fi
done

exec docker-entrypoint.sh postgres \
    -c ssl=on \
    -c ssl_min_protocol_version=TLSv1.3 \
    -c "ssl_cert_file=$TLS/tls.crt" \
    -c "ssl_key_file=$TLS/tls.key" \
    -c "ssl_ca_file=$TLS/ca.crt" \
    -c hba_file=/etc/papaia-assist/db/pg_hba-tls.conf
