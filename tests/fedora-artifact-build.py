"""Exercise Fedora artifact export and failed-rebuild handling at the Buildah boundary."""
from pathlib import Path
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
script = ROOT / '01_installation_dashboard/pipelines/scripts/build-fedora-vm.sh'
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    repo, out, image, bin_dir = (tmp / p for p in ('repo', 'out', 'image', 'bin'))
    for p in (repo / '02_workload/go', repo / 'small_fedora', out, image, bin_dir):
        p.mkdir(parents=True, exist_ok=True)
    (repo / '02_workload/go/main.go').write_text('source fixture')
    (repo / 'small_fedora/Containerfile').write_text('recipe fixture')
    formats = ('qcow2', 'vmdk', 'vhdx')
    for fmt in formats:
        p = image / f'small_fedora.{fmt}'
        p.write_bytes(f'new disk {fmt}'.encode())
        p.chmod(0o444)
    # A test double supplies Buildah's mounted artifact image. The real shell
    # script still stages source, exports files, sets permissions and cleans up.
    buildah = bin_dir / 'buildah'
    buildah.write_text('''#!/bin/bash
set -eu
shift  # --storage-driver=vfs
case "$1" in
  bud)
    context="${@: -1}"
    test -f "$context/02_workload/go/main.go"
    test -f "$context/small_fedora/Containerfile"
    test "${FAIL_BUILD:-no}" != yes ;;
  from) echo test-container ;;
  mount) echo "$TEST_IMAGE" ;;
  unmount|rm) ;;
  *) exit 2 ;;
esac
''')
    buildah.chmod(0o755)
    env = dict(os.environ, PATH=str(bin_dir)+os.pathsep+os.environ['PATH'],
               REPO_SRC=str(repo), OUTPUT_DIR=str(out), VM_ROLE='frontend', TEST_IMAGE=str(image))
    alpine = out / 'pw_frontend.qcow2'
    alpine.write_bytes(b'existing Alpine disk')
    def run(**extra):
        return subprocess.run(['bash', str(script)], env=dict(env, **extra), text=True, capture_output=True)
    result = run()
    assert result.returncode == 0, result.stdout + result.stderr
    for fmt in formats:
        dest = out / f'pw_fedora_go_frontend.{fmt}'
        assert dest.read_bytes() == (image / f'small_fedora.{fmt}').read_bytes()
        assert dest.stat().st_mode & 0o777 == 0o644
    result = run(FAIL_BUILD='yes')
    assert result.returncode != 0
    assert not list(out.glob('pw_fedora_go_frontend.*')), 'Failed rebuild left stale disks'
    assert alpine.read_bytes() == b'existing Alpine disk'
    # Incomplete export cannot publish a partial set, even after build success.
    (image / 'small_fedora.vhdx').unlink()
    result = run()
    assert result.returncode != 0 and not list(out.glob('pw_fedora_go_frontend.*'))
print('PASS: Fedora export names/content/permissions, failed rebuild invalidation, incomplete-set rejection; Alpine preserved')
