#!/usr/bin/env bash
# Run after role setup and initramfs creation, before removing the RPM database.
# Preserve runtime libraries, TLS trust, licences, diagnostics and backup tools.
set -euo pipefail
root=${1:?root filesystem}
role=${2:?base, frontend or backend}

# npm is a build tool: the service executes node directly. Resolve Fedora's
# versioned package names rather than assuming a particular Node major release.
mapfile -t npm_packages < <(rpm --root "$root" -qa --qf '%{NAME}\n' |
    grep -E '^nodejs([0-9]+)?-npm(-bin)?$' || true)
if ((${#npm_packages[@]})); then
    rpm --root "$root" -e --nodeps --noscripts "${npm_packages[@]}"
fi

rm -rf "$root/usr/share/bash-completion" "$root/usr/share/zsh" \
    "$root/usr/share"/gcc-*/python "$root/usr/share"/node-*/man \
    "$root/usr/lib/sysimage/libdnf5" "$root/etc/yum.repos.d" \
    "$root/etc/pki/rpm-gpg" "$root/usr/share/pki/rpm-gpg"

# These tools manage Cyrus SASL's own password database, which this workload
# doesn't use. Its shared library is still needed by PostgreSQL's dependencies.
rm -f "$root/usr/bin/cyrusbdb2current" "$root/usr/bin/sasldblistusers2" \
    "$root/usr/bin/saslpasswd2"
if [ "$role" = backend ]; then
    # No replication or in-place major-version upgrades in this fixed image.
    # Retain pg_dump/pg_restore, initdb, psql, pg_isready and maintenance tools.
    rm -f "$root/usr/bin/pg_basebackup" "$root/usr/bin/pg_createsubscriber" \
        "$root/usr/bin/pg_receivewal" "$root/usr/bin/pg_recvlogical" \
        "$root/usr/bin/pg_rewind" "$root/usr/bin/pg_upgrade" \
        "$root/usr/bin/pg_verifybackup"
fi

# Local /etc/passwd accounts; no managed homes, system extensions, portable
# services, systemd image updates, TPM ownership clearing or pstore collection.
# Masking also blocks D-Bus/other activation. Keep userdbd/logind, which are
# integrated with NSS/PAM, and keep network-online for infrastructure detection.
units=(systemd-homed.service systemd-homed-activate.service
    systemd-sysext.service systemd-confext.service systemd-portabled.service
    systemd-sysupdate.service systemd-sysupdate.timer
    systemd-sysupdate-reboot.service systemd-sysupdate-reboot.timer
    systemd-tpm2-clear.service systemd-pstore.service)
for unit in "${units[@]}"; do
    if [ -f "$root/usr/lib/systemd/system/$unit" ]; then
        chroot "$root" systemctl disable "$unit"
        chroot "$root" systemctl mask "$unit"
    fi
done
rm -f "$root/usr/lib/systemd/systemd-homed" "$root/usr/bin/homectl" \
    "$root/usr/lib/systemd/systemd-portabled" \
    "$root/usr/lib/systemd/systemd-sysupdate"

# Record deliberate file-level removals separately from the RPM package list.
install -Dm644 "${BASH_SOURCE[0]}" "$root/usr/share/small-fedora/trim-runtime.sh"
