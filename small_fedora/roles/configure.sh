#!/usr/bin/env bash
# Runs in the build container, before the rootfs package database is stripped.
set -euo pipefail
role=${1:?frontend or backend}
runtime=${2:-node}
case "$role" in frontend|backend) ;; *) exit 1 ;; esac
install -Dm755 /role-files/portable-infra-detect.sh /rootfs/usr/local/bin/portable-infra-detect.sh
install -Dm644 /role-files/portable-infra-detect.service /rootfs/etc/systemd/system/portable-infra-detect.service
chroot /rootfs systemctl enable portable-infra-detect.service avahi-daemon.service
# Keep the workload hostname rather than accepting a hypervisor-assigned hostname.
sed -i '/^\[DHCPv[46]\]/a UseHostname=no' /rootfs/etc/systemd/network/20-wired.network
if [ "$role" = frontend ]; then
    echo pw-frontend > /rootfs/etc/hostname
    mkdir -p /rootfs/opt/portable-workload
    cp -a /workload/public /rootfs/opt/portable-workload/
    case "$runtime" in
        go)
            install -Dm755 /workload/portable-workload-go /rootfs/usr/local/bin/portable-workload-go
            ;;
        node)
            cp /workload/server.js /workload/package.json /workload/package-lock.json /rootfs/opt/portable-workload/
            # Borrow build DNS for npm, then restore resolved's runtime symlink.
            rm /rootfs/etc/resolv.conf
            cp /etc/resolv.conf /rootfs/etc/resolv.conf
            chroot /rootfs /bin/bash -ec 'cd /opt/portable-workload; npm ci --omit=dev; npm cache clean --force'
            rm /rootfs/etc/resolv.conf
            ln -s ../run/systemd/resolve/stub-resolv.conf /rootfs/etc/resolv.conf
            ;;
        *) echo "Invalid frontend runtime: $runtime" >&2; exit 1 ;;
    esac
    install -Dm755 /role-files/start-frontend.sh /rootfs/usr/local/bin/start-frontend.sh
    if [ "$runtime" = go ]; then
        sed -i 's|exec /usr/bin/node /opt/portable-workload/server.js|exec /usr/local/bin/portable-workload-go|' /rootfs/usr/local/bin/start-frontend.sh
    fi
    install -Dm644 /role-files/portable-workload.service /rootfs/etc/systemd/system/portable-workload.service
    cat > /rootfs/etc/portable-workload.env <<'ENV'
DB_HOST=pw-backend-svc
DB_PORT=5432
DB_USER=todo
DB_PASSWORD=todo
DB_NAME=todo
PORT=80
ENV
    chroot /rootfs systemctl enable portable-workload.service
else
    echo pw-backend-svc > /rootfs/etc/hostname
    install -d -m 700 /rootfs/var/lib/pgsql/data
    chroot /rootfs chown -R postgres:postgres /var/lib/pgsql
    install -Dm755 /role-files/init-backend.sh /rootfs/usr/local/bin/init-backend.sh
    install -Dm644 /role-files/portable-postgresql.service /rootfs/etc/systemd/system/portable-postgresql.service
    install -Dm644 /role-files/pw-db-seed.service /rootfs/etc/systemd/system/pw-db-seed.service
    install -Dm755 /role-files/db-seed.sh /rootfs/usr/local/bin/pw-db-seed.sh
    chroot /rootfs systemctl disable postgresql.service 2>/dev/null || true
    chroot /rootfs systemctl enable portable-postgresql.service pw-db-seed.service
fi
