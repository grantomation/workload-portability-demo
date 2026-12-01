#!/usr/bin/env bash
# Runs as postgres on the real VM, where /dev and /proc are mounted.
set -euo pipefail
PGDATA=${PGDATA:-/var/lib/pgsql/data}
if [ ! -s "$PGDATA/PG_VERSION" ]; then
    initdb -D "$PGDATA" --encoding=UTF8 --locale=C.UTF-8
fi
if [ ! -f "$PGDATA/.portable-configured" ]; then
    echo "listen_addresses = '*'" >> "$PGDATA/postgresql.conf"
    cat > "$PGDATA/pg_hba.conf" <<'HBA'
local all all peer
host todo todo 0.0.0.0/0 scram-sha-256
host todo todo ::/0 scram-sha-256
HBA
    touch "$PGDATA/.portable-configured"
fi
