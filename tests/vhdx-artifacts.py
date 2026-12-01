"""Exercise artifact publishing; verify disk conversion too when qemu-img is installed."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = {d['metadata']['name']: d for d in yaml.safe_load_all(
    (ROOT / '01_installation_dashboard/pipelines/tekton/tasks.yml').read_text()) if d}
NAMES = [f'pw_{role}.{fmt}' for role in ('backend', 'frontend', 'fedora_go_backend', 'fedora_go_frontend')
         for fmt in ('qcow2', 'vmdk', 'vhdx')]

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    source, dest = root / 'source', root / 'dest'
    source.mkdir()
    dest.mkdir()
    for name in NAMES:
        (source / name).write_bytes(('disk contents: ' + name).encode())
    script = TASKS['copy-artifacts']['spec']['steps'][0]['script']
    script = script.replace('$(workspaces.source.path)', str(source)).replace(
        'DST="/artifacts"', f'DST="{dest}"')
    def publish():
        return subprocess.run(['bash', '-c', script], capture_output=True, text=True)
    result = publish()
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'Copied: 12/12' in result.stdout
    for name in NAMES:
        assert (source / name).read_bytes() == (dest / name).read_bytes()
    result = publish()
    assert result.returncode == 0 and 'Skipped: 12/12' in result.stdout
    for name in ('pw_frontend.vhdx', 'pw_fedora_go_frontend.vhdx', 'pw_fedora_go_backend.vmdk'):
        saved = (source / name).read_bytes()
        (source / name).unlink()
        result = publish()
        assert result.returncode != 0 and f'MISSING: {name}' in result.stdout
        (source / name).write_bytes(saved)
print('PASS: twelve-disk publishing, content preservation, deduplication and missing Alpine/Fedora artifact rejection')

if shutil.which('qemu-img'):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Nonzero data verifies the conversion preserves content, not just geometry.
        raw = root / 'source.raw'
        with raw.open('wb') as f:
            f.truncate(16 * 1024 * 1024)
            f.seek(1024 * 1024)
            f.write(b'portable workload disk data' * 1024)
        for name in ('build-vm.sh', 'build-golden-vm.sh'):
            source = (ROOT / '01_installation_dashboard/pipelines/scripts' / name).read_text()
            start = source.index('qemu-img convert -f qcow2 -O vhdx')
            command = source[start:source.index('\n\n', start)]
            qcow, vhdx = root / 'disk.qcow2', root / 'disk.vhdx'
            subprocess.run(['qemu-img', 'convert', '-f', 'raw', '-O', 'qcow2', str(raw), str(qcow)], check=True)
            subprocess.run(['bash', '-ec', command], env=dict(os.environ,
                GOLDEN_QCOW=str(qcow), GOLDEN_VHDX=str(vhdx)), check=True)
            subprocess.run(['qemu-img', 'compare', '-f', 'qcow2', '-F', 'vhdx', str(qcow), str(vhdx)], check=True)
    print('PASS: both builders convert nonzero disk contents to matching VHDX images')
else:
    print('SKIP: real disk conversion (qemu-img is not installed locally)')
