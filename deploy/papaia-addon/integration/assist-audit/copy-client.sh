#!/bin/sh
# Hands the audit client certificate of the source papaia-assist to the
# account assist-api runs as (ADR 0051), on every start of the add-on.
#
# The core writes client.crt, client.key (mode 0600) and ca.crt, its ingest CA,
# into its folder of the source (infra/audit/clients/papaia-assist), owned by
# root or by the account that owns its configuration, whichever ran
# papaia-ctl. This step runs as root with DAC_OVERRIDE, so it reads the key
# whoever owns it, and with CHOWN, so the copy belongs to the account of
# assist-api. assist-api gets all three files or none: a name that is
# missing, a link or no regular file leaves no copy, and the old copy goes,
# since a replaced certificate no longer counts at papaia-audit. The set is
# staged in a folder of its own and renamed into place, so a running
# assist-api never reads half of it. The step never stops the start: without
# the certificate the assistant works and its audit rows wait in the outbox.
#
# Usage: copy-client.sh <source folder> <target folder> <uid:gid>
set -eu

copy_client() { # source target owner
    rm -rf "$2.new"
    for name in ca.crt client.crt client.key; do
        if [ -L "$1/$name" ] || [ ! -f "$1/$name" ]; then
            rm -rf "$2"
            return 1
        fi
    done
    if ! { mkdir -m 0700 "$2.new" &&
        (umask 077 && cp "$1/ca.crt" "$1/client.crt" "$1/client.key" "$2.new/") &&
        chmod 0644 "$2.new/ca.crt" "$2.new/client.crt" &&
        chown -R "$3" "$2.new"; }; then
        rm -rf "$2.new" "$2"
        return 1
    fi
    rm -rf "$2"
    mv "$2.new" "$2"
}

if [ "$#" -ne 3 ]; then
    echo "usage: copy-client.sh <source folder> <target folder> <uid:gid>" >&2
    exit 2
fi

if copy_client "$1" "$2" "$3"; then
    echo "assist audit: the audit client certificate of papaia-assist is ready for assist-api"
else
    echo "assist audit: no usable audit client certificate of papaia-assist; the audit rows" \
        "wait in the outbox (papaia-ctl audit cert papaia-assist)" >&2
fi
