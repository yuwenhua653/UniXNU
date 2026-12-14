"""Bind a device package to the CI recipe and independently resolved Metal source."""
import hashlib
import json
import re
from pathlib import Path

from audit_userspace_artifact import require


def recipe_paths(repo):
    gpu = repo / 'myron-gpu'
    paths = [
        repo / '.github/workflows/myron-gpu-userspace.yml',
        gpu / 'userspace-inputs.json', gpu / 'prepare_userspace.py', gpu / 'build_userspace.py',
        gpu / 'native/dependencies.json', gpu / 'native/prepare_sources.py',
        gpu / 'native/userspace_contract.py', gpu / 'native/MyronGpuMailbox.h',
        gpu / 'native/MyronGpuPolicy.h', gpu / 'test_turnip_dynamic_state.py',
        gpu / 'test_heap_contract.py', gpu / 'test_userspace_transport.py', gpu / 'native/test_userspace.py',
        repo / 'scripts/build-turnip-darwin.py',
        repo / 'scripts/mesa_patch_identity.py', repo / 'scripts/requirements-adreno-compiler.txt',
        repo / 'scripts/data/adreno-compiler-inputs.json',
    ]
    mesa = json.loads(paths[-1].read_bytes())
    paths.extend(repo / rel for rel in mesa['patches'])
    paths.extend((gpu / 'patches').glob('*.patch'))
    for name in ('test_fence_budget.py', 'test_metal_compositor.py', 'test_worker_start.py'):
        if (gpu / name).exists():
            paths.append(gpu / name)
    return sorted({p.relative_to(repo).as_posix() for p in paths})


def recipe_digest(repo):
    rows = {}
    for name in recipe_paths(repo):
        path = repo / name
        require(not path.is_symlink() and path.is_file(), 'Missing or linked producer input: ' + name)
        rows[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def check_current(component, repo=None):
    repo = Path(__file__).resolve().parents[1] if repo is None else repo
    require(re.fullmatch('[0-9a-f]{64}', component.get('source_manifest_sha256', '')) and
            component.get('recipe_sha256') == recipe_digest(repo),
            'Metal producer sources changed or have no approved artifact. Promote the verified component first.')
