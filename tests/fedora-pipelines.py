"""Check executable Tekton wiring for both VM variants and publication gating."""
from pathlib import Path
import re
import subprocess
import yaml

ROOT = Path(__file__).resolve().parents[1]
directory = ROOT / '01_installation_dashboard/pipelines/tekton'
docs = [doc for path in directory.glob('*.yml')
        for doc in yaml.safe_load_all(path.read_text()) if isinstance(doc, dict)]
tasks = {d['metadata']['name']: d['spec'] for d in docs if d.get('kind') == 'Task'}
pipelines = {d['metadata']['name']: d['spec'] for d in docs if d.get('kind') == 'Pipeline'}

for name in ('2-build-backend-vm', '3-build-frontend-vm', '4-vm-tests', '5-deploy-artifact-server'):
    spec = pipelines[name]
    nodes = {t['name']: t for t in spec['tasks']}
    for task in spec['tasks'] + spec.get('finally', []):
        assert all(parent in nodes for parent in task.get('runAfter', [])), (name, task['name'])
        ref = task.get('taskRef', {})
        if 'resolver' in ref:
            continue
        definition = tasks[ref['name']]
        params = {p['name']: p for p in definition.get('params', [])}
        supplied = {p['name'] for p in task.get('params', [])}
        assert supplied <= params.keys(), (name, task['name'], supplied - params.keys())
        assert all('default' in p or key in supplied for key, p in params.items()), (name, task['name'])
        required = {w['name'] for w in definition.get('workspaces', []) if not w.get('optional')}
        assert required <= {w['name'] for w in task.get('workspaces', [])}, (name, task['name'])
        for binding in task.get('workspaces', []):
            assert binding['workspace'] in {w['name'] for w in spec.get('workspaces', [])}
    # Cycles must be rejected, not hidden behind runAfter string comparisons.
    def ancestors(node, seen=frozenset()):
        assert node not in seen, f'Cycle in {name}: {node}'
        parents = set(nodes[node].get('runAfter', []))
        return parents.union(*(ancestors(p, seen | {node}) for p in parents))
    for node in nodes:
        ancestors(node)
    if name == '4-vm-tests':
        assert {'test-legacy-frontend', 'test-fedora-workload', 'test-fedora-route-api'} <= ancestors('refresh-artifact-server')
        assert 'cleanup-alpine-test-vms' in ancestors('deploy-fedora-test-vms')
        for role in ('backend', 'frontend'):
            params = {p['name']: p['value'] for p in nodes['package-fedora-' + role]['params']}
            assert params['variant'] == 'fedora-go' and params['role'] == role
    elif name.startswith(('2-', '3-')):
        role = 'backend' if name.startswith('2-') else 'frontend'
        assert nodes[f'build-{role}-vm']['runAfter'] == nodes[f'build-fedora-{role}-vm']['runAfter']

# Parse every shell step touched by the integration, after neutralizing Tekton
# substitutions. This catches malformed heredocs and shell cases in YAML.
for name in ('build-fedora-vm', 'test-fedora-workload', 'package-vm-containerdisk',
             'deploy-test-vms', 'cleanup-test-vms', 'validate-vm-artifacts',
             'check-artifacts-exist', 'copy-artifacts', 'refresh-artifact-server', 'verify-artifact-server'):
    for step in tasks[name]['steps']:
        script = re.sub(r'\$\((?:params|workspaces|results|context)\.[^)]+\)', 'placeholder', step.get('script', ''))
        result = subprocess.run(['bash', '-n'], input=script, text=True, capture_output=True)
        assert result.returncode == 0, (name, result.stderr)

print('PASS: both variants wired, required task inputs bound, publication gated by both guest tests, shell steps parse')
