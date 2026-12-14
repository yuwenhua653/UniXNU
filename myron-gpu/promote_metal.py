#!/usr/bin/env python3
"""Promote one successful Metal build against independently resolved inputs."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

from audit_userspace_artifact import require, sha
from check_data_helper_contract import check as check_helper
from fetch_package_components import validate_run
from metal_source_binding import check_current, recipe_digest, recipe_paths
from prepare_metal_sidecars import CONTRACT, prepare, verify_owner_policy

ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = ROOT / 'myron-gpu/metal-addon-contract.json'
ARTIFACT_NAME = 'myron-ios27-gpu-userspace-candidate'
PLUGIN = 'addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal'
TURNIP = 'addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib'


def producer_pin(run, artifacts, run_id, commit):
    require(run_id > 0 and re.fullmatch('[0-9a-f]{40}', commit), 'Expected full producer commit and run ID')
    pin = {'run': run_id, 'commit': commit}
    validate_run(run, 'yuwenhua653/UniXNU', 'codex/myron-iphone27', pin, 'myron-gpu-userspace.yml', ARTIFACT_NAME)
    matches = [art for art in artifacts['artifacts'] if art['name'] == ARTIFACT_NAME and not art['expired']]
    require(len(matches) == 1, 'Expected one live candidate in the producer run')
    item = matches[0]
    source = item['workflow_run']
    require(source['id'] == run_id and source['head_sha'] == commit and
            source['head_branch'] == run['head_branch'] and
            source['head_repository_id'] == run['head_repository']['id'] and
            source['repository_id'] == run['repository']['id'], 'Artifact origin differs from successful run')
    require(re.fullmatch('sha256:[0-9a-f]{64}', item['digest'] or ''), 'Missing Actions ZIP SHA-256')
    pin['artifact_sha256'] = item['digest'][7:]
    return pin


def contract_from_report(report, previous):
    changed = {'component', 'outputs', 'addon_files', 'owner_cdhashes', 'owner_constraint_categories'}
    for key in previous.keys() - changed:
        require(previous[key] == report[key], 'Unrelated package contract would change: ' + key)
    require(report['component']['artifact_sha256'] != previous['component']['artifact_sha256'] and
            report['addon_files'][PLUGIN]['sha256'] != previous['addon_files'][PLUGIN]['sha256'],
            'Candidate has the previous Metal frontend or archive')
    if not previous['component'].get('source_manifest_sha256'):
        require(report['addon_files'][TURNIP]['sha256'] != previous['addon_files'][TURNIP]['sha256'],
                'First source-bound promotion must include the updated Turnip driver')
    require(set(report['addon_files']) == set(previous['addon_files']), 'Unexpected addon inventory')
    for name, item in previous['addon_files'].items():
        require(report['addon_files'][name]['mode'] == item['mode'], 'Addon mode changed: ' + name)
        if not name.startswith('addons/NativeAdrenoMetal.bundle/'):
            require(report['addon_files'][name] == item, 'Non-Metal addon changed: ' + name)
    return {key: report[key] for key in previous}


def qualify(args):
    pin = producer_pin(json.loads(args.run_json.read_bytes()), json.loads(args.artifacts_json.read_bytes()),
                       args.run_id, args.commit)
    require(pin['run'] != CONTRACT['component']['run'], 'Previous component is still selected')
    require(sha(args.artifact.read_bytes()) == pin['artifact_sha256'], 'Candidate differs from Actions digest')
    # A shallow checkout works when it contains the explicitly named producer commit.
    paths = recipe_paths(ROOT)
    tracked = subprocess.check_output(['git', '-C', ROOT, 'ls-tree', '-r', '--name-only', '-z',
                                       args.commit, '--', *paths]).decode().split('\0')
    require(set(tracked[:-1]) == set(paths), 'Local producer inputs are absent from the verified commit')
    subprocess.run(['git', '-C', ROOT, 'diff', '--exit-code', '--quiet', args.commit,
                    '--', *paths, 'myron-gpu/patches'], check=True)
    pin['recipe_sha256'] = recipe_digest(ROOT)
    with tempfile.TemporaryDirectory(prefix='myron-metal-promote-') as directory:
        tmp = Path(directory)
        # Reconstruct the source manifest independently from the checkout and pinned (offline) references.
        subprocess.run([sys.executable, ROOT / 'myron-gpu/prepare_userspace.py',
                        '--references', args.references, '--native-references', args.native_references,
                        '--out', tmp / 'resolved'], check=True)
        expected = (tmp / 'resolved/userspace-source.json').read_bytes()
        with zipfile.ZipFile(args.artifact) as archive:
            require(archive.read('userspace-source.json') == expected, 'Candidate differs from resolved sources')
        pin['source_manifest_sha256'] = sha(expected)
        check_current(pin, ROOT)
        check_helper()
        out = tmp / 'sidecars'
        report = prepare(args.artifact, args.original_trust, out, args.helper, component=pin)
        result = contract_from_report(report, CONTRACT)
        verify_owner_policy((out / 'kernel.macho.trustcache').read_bytes(), result['owner_cdhashes'])
        for name, item in result['outputs'].items():
            raw = (out / name).read_bytes()
            require(item == dict(bytes=len(raw), sha256=sha(raw)), 'Sidecar readback differs: ' + name)
        return result


def publish(path, original, contract):
    # Serialize concurrent promotions; an incomplete or stale qualification cannot replace the pin.
    import fcntl
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        require(json.loads(path.read_bytes()) == original, 'Component contract changed during verification')
        with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            try:
                temp.chmod(path.stat().st_mode & 0o777)
                json.dump(contract, stream, indent=2)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
    finally:
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-current', action='store_true', help='Check existing contract against current producer inputs')
    parser.add_argument('--write', action='store_true', help='Replace the contract atomically after qualification')
    for name in ('run-json', 'artifacts-json', 'artifact', 'helper', 'original-trust', 'references', 'native-references'):
        parser.add_argument('--' + name, type=Path)
    parser.add_argument('--commit')
    parser.add_argument('--run-id', type=int)
    args = parser.parse_args()
    if args.check_current:
        require(not args.write, 'Cannot promote in check-only mode')
        check_current(CONTRACT['component'])
        return
    if any(v is None for k, v in vars(args).items() if k not in ('check_current', 'write')):
        parser.error('promotion requires the exact run, commit, both API responses, archives, trust and references')
    result = qualify(args)
    if args.write:
        publish(CONTRACT_PATH, CONTRACT, result)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
