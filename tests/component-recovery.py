"""Check final-task wiring and execute its recovery script with a fake oc."""
from pathlib import Path
import os, subprocess, tempfile
import yaml
root = Path(__file__).resolve().parents[1]
pipeline = yaml.safe_load((root/'01_installation_dashboard/pipelines/tekton/pipeline-6-migration-components.yml').read_text())
recovery = pipeline['spec']['finally'][0]
assert 'when' not in recovery and 'runAfter' not in recovery
assert '$(tasks.' not in str(recovery), 'Recovery must not depend on potentially absent build results'
script = recovery['taskSpec']['steps'][0]['script'].replace('$(params.namespace)', 'test-ns')
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    oc = tmp/'oc'
    oc.write_text('''#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$OC_LOG"
if [ "$1" = exec ] && [ "$FAIL_READ" = 1 ]; then exit 1; fi
''')
    oc.chmod(0o755)
    for fail in ('0', '1'):
        log = tmp/('calls'+fail)
        env = dict(os.environ, PATH=str(tmp)+os.pathsep+os.environ['PATH'], OC_LOG=str(log), FAIL_READ=fail)
        result = subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True)
        calls = log.read_text()
        assert 'rollout restart deployment/artifacts' in calls
        assert 'rollout status deployment/artifacts' in calls
        assert 'http://localhost:8080/api/files' in calls
        assert (result.returncode == 0) == (fail == '0')
print('PASS: unconditional finally recovery wiring; restart, rollout and storage verification; failed verification propagates')
