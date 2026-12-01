"""Exercise frontend Service-DNS/mDNS selection without booting a guest."""
from pathlib import Path
import os, subprocess, tempfile
ROOT = Path(__file__).resolve().parents[1]
source = (ROOT/'small_fedora/roles/start-frontend.sh').read_text()
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    envfile = tmp/'workload.env'
    def executable(name, text):
        p = tmp/name
        p.write_text('#!/bin/bash\n'+text)
        p.chmod(0o755)
        return p
    executable('virt-what', 'echo "$FAKE_PLATFORM"\n')
    executable('avahi-resolve', 'test "$MDNS_OK" = yes || exit 1\nprintf "pw-backend-svc.local\\t192.0.2.10\\n"\n')
    node = executable('node', 'printf "%s:%s" "$DB_HOST" "$PORT"\n')
    script = source.replace('/etc/portable-workload.env', str(envfile)).replace('/usr/bin/node', str(node))
    for platform, host, mdns, expected in [
        ('kvm', 'pw-backend-svc', 'no', 'pw-backend-svc:80'),
        ('vmware', 'pw-backend-svc', 'yes', '192.0.2.10:80'),
        ('vmware', 'pw-backend-svc', 'no', None),
        ('vmware', '192.0.2.20', 'no', '192.0.2.20:80'),
    ]:
        envfile.write_text(f'DB_HOST={host}\nPORT=80\n')
        env = dict(os.environ, PATH=str(tmp)+os.pathsep+os.environ['PATH'], FAKE_PLATFORM=platform, MDNS_OK=mdns)
        r = subprocess.run(['bash','-c',script],env=env,text=True,capture_output=True)
        if expected is None:
            assert r.returncode != 0 and not r.stdout
        else:
            assert r.returncode == 0 and r.stdout == expected,(r.stdout,r.stderr)
print('PASS: KVM Service DNS, legacy mDNS, retryable discovery failure and explicit backend-IP override')
