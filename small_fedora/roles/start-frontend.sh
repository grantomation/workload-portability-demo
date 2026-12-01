#!/usr/bin/env bash
set -euo pipefail
set -a
source /etc/portable-workload.env
set +a
# OpenShift uses Service DNS; the legacy network uses Avahi, just like Alpine.
if ! virt-what 2>/dev/null | grep -qi kvm && [ "$DB_HOST" = pw-backend-svc ]; then
    resolved=$(avahi-resolve -4 --name pw-backend-svc.local) || exit 1
    read -r hostname address <<< "$resolved"
    test -n "$address"
    export DB_HOST="$address"
fi
exec /usr/bin/node /opt/portable-workload/server.js
