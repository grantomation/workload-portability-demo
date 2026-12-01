"""Run in the lab Job; test real guests and their shared application/database."""
import json
import os
import subprocess
import time
import urllib.request
import uuid

NAMESPACE = os.environ.get('TARGET_NAMESPACE', '')
HOST_SUFFIX = f'.{NAMESPACE}.svc.cluster.local' if NAMESPACE else ''
BASE = 'http://pw-frontend-svc' + HOST_SUFFIX
os.environ['SSHPASS'] = 'openshift'

def ssh(host, script, timeout=420):
    result = subprocess.run([
        'sshpass', '-e', 'ssh', '-o', 'StrictHostKeyChecking=no',
        '-o', 'UserKnownHostsFile=/dev/null', '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=5',
        'root@'+host+HOST_SUFFIX, 'bash -se'
    ], input=script, text=True, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'{host}: guest check failed\n{result.stdout}\n{result.stderr}')
    return result.stdout

def wait_for(description, action, timeout=480):
    deadline = time.monotonic() + timeout
    while True:
        try:
            result = action()
            print('PASS:', description, flush=True)
            return result
        except (AssertionError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            if time.monotonic() >= deadline:
                raise RuntimeError(f'Timed out: {description}: {error}') from error
            time.sleep(5)

def api(path, data=None, method=None):
    payload = None if data is None else json.dumps(data).encode()
    request = urllib.request.Request(BASE+path, data=payload, method=method,
                                     headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=10) as response:
        body = response.read()
        return json.loads(body) if body else None

def health():
    assert api('/health')['database'] == 'connected'

def guest_checks(role):
    expected = 'pw-backend-svc' if role == 'backend' else 'pw-frontend'
    services = 'portable-postgresql pw-db-seed' if role == 'backend' else 'portable-workload'
    runtime_check = ''
    if role == 'frontend' and os.environ.get('EXPECTED_FRONTEND_RUNTIME') == 'go':
        runtime_check = '''test -x /usr/local/bin/portable-workload-go
test ! -e /usr/bin/node
test ! -e /usr/bin/npm
test ! -d /opt/portable-workload/node_modules
test "$(readlink /proc/$(systemctl show -p MainPID --value portable-workload)/exe)" = /usr/local/bin/portable-workload-go'''
    return f'''set -euo pipefail
cat /etc/fedora-release
uname -r
test -d /sys/firmware/efi
test "$(cat /etc/hostname)" = {expected}
systemctl is-system-running --wait
systemctl is-active sshd systemd-networkd systemd-resolved avahi-daemon qemu-guest-agent portable-infra-detect {services}
test -z "$(systemctl --failed --no-legend --plain)"
resolvectl query kubernetes.default.svc.cluster.local
avahi-resolve -4 --name {expected}.local
cat /run/portable-infra
df -h / /efi
free -m
systemd-analyze time
{runtime_check}
'''

def main():
    for role in ('backend', 'frontend'):
        host = f'pw-{role}-svc'
        wait_for(role+' SSH', lambda: ssh(host, 'true', timeout=10))
        print(ssh(host, guest_checks(role)), flush=True)
        print('PASS:', role, 'guest services, local Avahi announcement and cluster DNS', flush=True)
    wait_for('frontend connects to PostgreSQL on port 5432', health)
    with urllib.request.urlopen(BASE+'/', timeout=10) as response:
        assert b'<html' in response.read().lower()
    infra = api('/api/infra')
    assert infra['source'] == 'oauth', infra
    assert infra['platform'] not in ('Unknown', 'Detecting...', 'Legacy Infra'), infra
    print('PASS: frontend HTML on port 80 and platform detection:', infra, flush=True)
    stop = api('/api/stops', {'name': 'Fedora smoke '+uuid.uuid4().hex[:8], 'x': 35, 'y': 55})
    stop_id = int(stop['id'])
    try:
        assert stop['url'] == infra['platform'], stop
        assert any(row['id'] == stop_id for row in api('/api/stops'))
        # Direct SQL confirms the stop is in the backend database, not an in-memory mock.
        query = f"SELECT row_to_json(s) FROM stops s WHERE id={stop_id}"
        sql = f'''su -s /bin/sh postgres -c "psql -X -A -t -v ON_ERROR_STOP=1 -d todo -c '{query}'"'''
        persisted = json.loads(ssh('pw-backend-svc', sql))
        assert persisted['name'] == stop['name'] and persisted['url'] == stop['url']
        # Re-run seed to prove it is safe, then restart the database and frontend.
        ssh('pw-backend-svc', 'systemctl restart pw-db-seed; systemctl restart portable-postgresql')
        wait_for('frontend recovers after database restart', health)
        ssh('pw-frontend-svc', 'systemctl restart portable-workload')
        wait_for('frontend recovers after its own restart', health)
        assert any(row['id'] == stop_id and row['name'] == stop['name'] for row in api('/api/stops'))
        print('PASS: saved stop survives database seed rerun and both service restarts', flush=True)
    finally:
        api(f'/api/stops/{stop_id}', method='DELETE')
    assert all(row['id'] != stop_id for row in api('/api/stops'))
    print('PASS: Fedora frontend/backend workload, database writes, platform labels, restart recovery and delete', flush=True)

if __name__ == '__main__':
    main()
