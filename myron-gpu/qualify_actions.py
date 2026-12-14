#!/usr/bin/env python3
"""Qualify a completed myron Metal run on a read-only Actions runner.

Emit only the proposed JSON contract. Never push it or publish the binary
inputs. The same promote_metal checks also run for an offline promotion.
"""
import argparse
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import tomllib
from types import SimpleNamespace

from audit_userspace_artifact import require, sha
from fetch_package_components import api, download, resolve
from prepare_metal_sidecars import DATA_HELPER, ORIGINAL_MODULES, ORIGINAL_SHA
from promote_metal import ROOT, ARTIFACT_NAME, producer_pin, qualify

REPO = 'yuwenhua653/UniXNU'
BRANCH = 'codex/myron-iphone27'
PROFILE = 'device/myron27/upstream-overlay/profiles/os/ios-27.0.1-24A446-iphone12-1/profile.toml'


def original_bundle(folder):
    sys.path.insert(0, str(ROOT / 'scripts'))
    from unixnu.ipsw import Ipsw, im4p_payload
    inputs = json.loads((ROOT / 'myron27-inputs.json').read_bytes())
    board = tomllib.loads(inputs['files'][PROFILE]['content'])
    spec = board['ipsw']
    require(spec['build'] == '24A446' and spec['product'] == 'iPhone12,1', 'Wrong donor')
    source = Ipsw(SimpleNamespace(board=board, out_root=folder), spec['url'])
    blocks = {}
    for name in ('StaticTrustCache', 'Cryptex1,SystemTrustCache'):
        member = source.extract(name)
        raw = member.read_bytes()
        require(sha(raw) == spec['sha256'][member.name], 'Wrong IPSW member')
        block = im4p_payload(raw)
        blocks[sha(block)] = block
    require(set(blocks) == set(ORIGINAL_MODULES), 'Original modules differ')
    first, second = [blocks[key] for key in ORIGINAL_MODULES]
    bundle = struct.pack('<III', 2, 12, 12 + len(first)) + first + second
    require(sha(bundle) == ORIGINAL_SHA, 'Original bundle differs')
    return bundle


def prepare_inputs(folder):
    original = folder/'original.bin'
    original.write_bytes(original_bundle(folder))
    subprocess.run([sys.executable, ROOT/'myron-gpu/prepare_userspace.py', '--fetch',
                    '--references', folder/'metal-refs', '--native-references', folder/'native-refs',
                    '--out', folder/'independent'], check=True)
    print('Independent source SHA-256', sha((folder/'independent/userspace-source.json').read_bytes()))


def audit(run_id, commit, folder):
    endpoint = f'repos/{REPO}/actions/runs/{run_id}'
    run = api(endpoint)
    artifacts = api(endpoint + '/artifacts?per_page=100')
    pin = producer_pin(run, artifacts, run_id, commit)
    subprocess.run(['git', 'merge-base', '--is-ancestor', commit, 'HEAD'], cwd=ROOT, check=True)
    item = next(a for a in artifacts['artifacts'] if a['name'] == ARTIFACT_NAME and not a['expired'])
    args = argparse.Namespace(run_id=run_id, commit=commit, run_json=folder/'run.json',
                              artifacts_json=folder/'artifacts.json', artifact=folder/'candidate.zip',
                              helper=folder/'helper.zip', original_trust=folder/'original.bin',
                              references=folder/'metal-refs', native_references=folder/'native-refs')
    args.run_json.write_text(json.dumps(run))
    args.artifacts_json.write_text(json.dumps(artifacts))
    helper_id = resolve(REPO, BRANCH, DATA_HELPER, 'myron-data-helper.yml', 'myron-ios27-data-helper-candidate')
    download(REPO, helper_id, args.helper)
    download(REPO, item['id'], args.artifact)
    require(sha(args.helper.read_bytes()) == DATA_HELPER['artifact_sha256'] and
            sha(args.artifact.read_bytes()) == pin['artifact_sha256'], 'Incorrect artifact bytes')
    prepare_inputs(folder)
    return qualify(args)


if __name__ == '__main__':
    require(os.environ['GITHUB_REPOSITORY'] == REPO and os.environ['GITHUB_REF_NAME'] == BRANCH,
            'Unexpected source')
    head = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_bytes())['head_commit']
    match = re.fullmatch(r'Qualify myron Metal ([1-9][0-9]{0,18}) ([0-9a-f]{40})', head['message'])
    require(head['id'] == os.environ['GITHUB_SHA'], 'Mismatched event')
    if head['message'] == 'Check myron Metal audit inputs (Intel host)':
        with tempfile.TemporaryDirectory(prefix='myron-inputs-') as tmp:
            folder = Path(tmp)
            prepare_inputs(folder)
            helper = resolve(REPO, BRANCH, DATA_HELPER, 'myron-data-helper.yml', 'myron-ios27-data-helper-candidate')
            print('PASS original modules and pinned helper', helper)
        sys.exit(0)
    require(match, 'Expected a run ID and full commit')
    with tempfile.TemporaryDirectory(prefix='myron-qualify-') as tmp:
        result = audit(int(match[1]), match[2], Path(tmp))
        print('MYRON_QUALIFIED=' + json.dumps(result, separators=(',', ':')))
