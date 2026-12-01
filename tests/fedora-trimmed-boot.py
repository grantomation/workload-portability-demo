"""Boot a disposable snapshot under x86 QEMU/OVMF, including on ARM hosts.

Run inside a tools container with qemu-system-x86_64, edk2-ovmf, sshpass and ssh.
Arguments: qcow2 path, frontend|backend. No ARO access or source-disk writes.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import time

image, role = sys.argv[1:]
assert role in ('frontend', 'backend')
os.environ['SSHPASS'] = 'openshift'
ssh = ['sshpass', '-e', 'ssh', '-p', '2222', '-o', 'StrictHostKeyChecking=no',
       '-o', 'UserKnownHostsFile=/dev/null', '-o', 'LogLevel=ERROR',
       '-o', 'ConnectTimeout=3', 'root@127.0.0.1']
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    shutil.copy('/usr/share/edk2/ovmf/OVMF_VARS.fd', tmp/'vars.fd')
    log = tmp/'serial.log'
    qemu = subprocess.Popen([
        'qemu-system-x86_64', '-machine', 'q35', '-accel', 'tcg', '-cpu', 'max',
        '-m', '1024', '-smp', '2', '-snapshot',
        '-drive', 'if=pflash,format=raw,readonly=on,file=/usr/share/edk2/ovmf/OVMF_CODE.fd',
        '-drive', f'if=pflash,format=raw,file={tmp}/vars.fd',
        '-drive', f'file={image},format=qcow2,if=virtio',
        '-netdev', 'user,id=n0,hostfwd=tcp:127.0.0.1:2222-:22', '-device', 'virtio-net-pci,netdev=n0',
        '-device', 'virtio-serial', '-chardev', f'socket,path={tmp}/qga.sock,server=on,wait=off,id=qga',
        '-device', 'virtserialport,chardev=qga,name=org.qemu.guest_agent.0',
        '-display', 'none', '-serial', f'file:{log}',
    ])
    try:
        deadline = time.monotonic() + 600
        while True:
            if qemu.poll() is not None:
                raise RuntimeError('QEMU exited')
            result = subprocess.run(ssh + ['true'], capture_output=True, timeout=10)
            if result.returncode == 0:
                break
            if time.monotonic() > deadline:
                raise RuntimeError('Guest SSH did not become ready')
            time.sleep(3)
        # This standalone boot has no backend network peer. API/database parity
        # is covered separately; allow frontend startup without mDNS discovery.
        setup = '' if role == 'backend' else '''
sed -i 's/^DB_HOST=.*/DB_HOST=127.0.0.1/' /etc/portable-workload.env
systemctl restart portable-workload
'''
        service = 'portable-postgresql pw-db-seed' if role == 'backend' else 'portable-workload'
        script = f'''set -euo pipefail
{setup}
test -d /sys/firmware/efi
systemctl is-system-running --wait
systemctl is-active sshd systemd-networkd systemd-resolved avahi-daemon qemu-guest-agent {service}
test -z "$(systemctl --failed --no-legend --plain)"
for unit in systemd-homed.service systemd-homed-activate.service systemd-sysext.service systemd-confext.service systemd-portabled.service systemd-pstore.service; do
  test "$(systemctl is-enabled "$unit" || true)" = masked
  ! systemctl is-active --quiet "$unit"
done
test ! -e /usr/bin/npm
test ! -e /usr/bin/cyrusbdb2current
test ! -d /usr/share/bash-completion
resolvectl query fedoraproject.org
touch /var/tmp/write-check
rm /var/tmp/write-check
df -m / /efi
systemd-analyze time
'''
        result = subprocess.run(ssh + ['bash -se'], input=script, text=True,
                                capture_output=True, timeout=240)
        print(result.stdout, flush=True)
        if result.returncode:
            raise RuntimeError(result.stderr)
        print(f'PASS: trimmed {role}: UEFI boot, SSH, services, disabled services, DNS and writable disk', flush=True)
    except Exception:
        if log.exists():
            print(log.read_text(errors='replace')[-16000:])
        raise
    finally:
        qemu.terminate()
        try:
            qemu.wait(timeout=10)
        except subprocess.TimeoutExpired:
            qemu.kill()
            qemu.wait()
