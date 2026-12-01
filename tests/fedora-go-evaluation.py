"""Compare Node and Go against an isolated, real PostgreSQL container.

Requires the three local *trimmed-rootfs / go-evaluation-rootfs images.
Creates and removes its own containers/network; never connects to ARO.
"""
import datetime
import hashlib
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
import uuid

prefix = 'fedora-eval-' + uuid.uuid4().hex[:8]
network = prefix
db = prefix + '-db'
containers = []


def run(*args):
    return subprocess.check_output(['podman', *args], text=True, stderr=subprocess.STDOUT).strip()


def wait(action, timeout=90):
    deadline = time.monotonic() + timeout
    while True:
        try:
            return action()
        except (AssertionError, OSError, subprocess.CalledProcessError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)


def sql(query):
    return run('exec', '--user', 'postgres', db, 'psql', '-XAt', '-v', 'ON_ERROR_STOP=1', '-d', 'todo', '-c', query)


def check(role, image, executable):
    sql('TRUNCATE stops RESTART IDENTITY')
    name = prefix + '-' + role
    containers.append(name)
    run('run', '-d', '--name', name, '--platform', 'linux/amd64', '--network', network,
        '--restart', 'on-failure:3',
        '-p', '127.0.0.1::8080', '-e', 'PORT=8080', '-e', 'DB_HOST=pw-backend-svc',
        '-e', 'DB_USER=todo', '-e', 'DB_PASSWORD=todo', '-e', 'DB_NAME=todo',
        '--entrypoint', executable[0], image, *executable[1:])
    base = 'http://' + run('port', name, '8080/tcp')

    def request(path, data=None, method=None, raw=False):
        req = urllib.request.Request(base + path,
            data=None if data is None else json.dumps(data).encode(), method=method,
            headers={'Content-Type': 'application/json'})
        try:
            response = urllib.request.urlopen(req, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read()
            return response.status, body if raw else json.loads(body) if body else None

    def healthy():
        status, body = request('/health')
        assert status == 200 and body['database'] == 'connected', (status, body)

    wait(healthy)
    status, html = request('/', raw=True)
    assert status == 200 and b'<html' in html.lower()
    assert request('/api/stops') == (200, [])
    assert request('/api/infra')[1]['source'] == 'pending'
    run('exec', name, 'bash', '-c', '''printf '%s' '{"platform":"Azure Red Hat OpenShift","source":"oauth"}' > /run/portable-infra''')
    assert request('/api/infra')[1]['source'] == 'oauth'
    for body in ({'name': '', 'x': 5, 'y': 5}, {'name': 'test', 'x': 'bad', 'y': 1}, {'name': 'test'}):
        assert request('/api/stops', body)[0] == 400
    palette = ['#e5484d', '#f2820c', '#2fa45a', '#0aa2b0', '#3b6ef0', '#8b5cf6', '#d6409f', '#b45309']
    for i in range(10):
        status, item = request('/api/stops', {'name': "  Sydney 🌏 '); DROP TABLE stops; --  ", 'x': '-5', 'y': 120})
        assert status == 201 and item['id'] == i+1, (status,item)
        assert item['x'] == 2 and item['y'] == 95
        assert item['name'] == "Sydney 🌏 '); DROP TABLE stops; --"
        assert item['color'] == palette[i % 8]
        assert item['url'] == 'Azure Red Hat OpenShift'
        datetime.datetime.fromisoformat(item['created_at'].replace('Z', '+00:00'))
    rows = request('/api/stops')[1]
    assert request('/db')[1] == {'status': 'ok', 'count': 10, 'rows': rows}
    assert sql('SELECT count(*) FROM stops') == '10'
    persisted = json.loads(sql('SELECT row_to_json(s) FROM stops s WHERE id=1'))
    assert persisted['name'] == rows[0]['name'] and persisted['url'] == rows[0]['url']
    # The same database files survive a genuine PostgreSQL process restart.
    run('stop', '-t', '10', db)
    # Match portable-workload.service's restart policy: Node can exit on an
    # idle pg Pool error, so allow its supervisor to restart during the outage.
    def unavailable():
        assert request('/health')[0] == 503
    wait(unavailable)
    run('start', db)
    wait(healthy)
    assert request('/api/stops')[1] == rows
    run('restart', '-t', '5', name)
    wait(healthy)
    assert request('/api/stops')[1] == rows
    assert request('/api/stops/1', method='DELETE') == (204, None)
    assert request('/api/stops/1', method='DELETE') == (404, {'error':'Stop not found'})
    assert sql('SELECT count(*) FROM stops') == '9'
    print(f'PASS: {role}: HTML, platform refresh, validation, clamping, colors, SQL persistence, DB outage/recovery, app restart and delete', flush=True)
    run('stop', '-t', '5', name)
    return hashlib.sha256(html).hexdigest(), [{k:v for k,v in row.items() if k != 'created_at'} for row in rows]


try:
    run('network', 'create', network)
    containers.append(db)
    run('run', '-d', '--name', db, '--platform', 'linux/amd64', '--network', network,
        '--network-alias', 'pw-backend-svc', '--entrypoint', '/bin/bash',
        os.environ.get('DB_IMAGE', 'localhost/small-fedora-backend-trimmed-rootfs'), '-ec',
        'mkdir -p /run/postgresql; chown postgres:postgres /run/postgresql; '
        'exec su -s /bin/bash postgres -c "/usr/local/bin/init-backend.sh; exec /usr/bin/postgres -D /var/lib/pgsql/data"')
    wait(lambda: run('exec', db, 'pg_isready'))
    run('exec', '--user', 'postgres', db, '/usr/local/bin/pw-db-seed.sh')
    run('exec', '--user', 'postgres', db, '/usr/local/bin/pw-db-seed.sh')
    node = check('node', 'localhost/small-fedora-frontend-trimmed-rootfs', ['/usr/bin/node','/opt/portable-workload/server.js'])
    go = check('go', os.environ.get('GO_IMAGE', 'localhost/small-fedora-go-evaluation-rootfs'), ['/usr/local/bin/portable-workload-go'])
    assert node == go, 'Node/Go HTML or API results differ'
    print('PASS: Node and Go return identical UI and saved point values', flush=True)
except Exception:
    for container in containers:
        try:
            print(run('logs', '--tail', '30', container))
        except subprocess.CalledProcessError:
            pass
    raise
finally:
    for container in reversed(containers):
        subprocess.run(['podman','rm','-f',container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(['podman','network','rm',network], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
