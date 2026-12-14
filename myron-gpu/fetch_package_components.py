#!/usr/bin/env python3
"""Resolve the two signed package inputs by producer and digest, never by latest ID."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from audit_userspace_artifact import require, sha
from metal_source_binding import check_current
from prepare_metal_sidecars import COMPONENT, CONTRACT, DATA_HELPER, addon, verified_files


def api(endpoint):
    return json.loads(subprocess.check_output(['gh', 'api', endpoint]))


def validate_run(run, repository, branch, pin, workflow, name):
    require(run['id'] == pin['run'] and run['head_sha'] == pin['commit']
            and run['path'] == f'.github/workflows/{workflow}'
            and run['head_branch'] == branch and run['event'] in ('push', 'workflow_dispatch')
            and run['head_repository']['full_name'].casefold() == repository.casefold(),
            f"Unexpected source for {name} in run {pin['run']}")
    require(run['status'] == 'completed' and run['conclusion'] == 'success',
            f"Producer {pin['run']} for {name} has not completed successfully")


def resolve(repository, branch, pin, workflow, name, cached=None):
    run_url = f"repos/{repository}/actions/runs/{pin['run']}"
    run = api(run_url)
    validate_run(run, repository, branch, pin, workflow, name)
    # The cache can outlive the original artifact. Keep checking the producer
    # and require the exact ZIP bytes before the normal signed-file audit.
    if (cached is not None and not cached.is_symlink() and cached.is_file()
            and sha(cached.read_bytes()) == pin['artifact_sha256']):
        return None
    artifacts = api(f'{run_url}/artifacts?per_page=100')['artifacts']
    live = [item for item in artifacts if item['name'] == name and not item['expired']]
    require(live, f"{name} expired or missing. Rebuild run {pin['run']} and verify its new ZIP digest")
    matching = [item for item in live if item['digest'] == 'sha256:' + pin['artifact_sha256']]
    require(len(matching) == 1, f"Expected one pinned {name} ZIP from run {pin['run']}")
    return matching[0]['id']


def download(repository, artifact_id, path):
    endpoint = f'repos/{repository}/actions/artifacts/{artifact_id}/zip'
    with path.open('wb') as output:
        subprocess.run(['gh', 'api', endpoint], stdout=output, check=True)


def check_addon(metal, helper):
    # This is the same signed file inventory used by the final packaging step.
    report, files = verified_files(metal, helper)
    inventory = {name: dict(mode=mode, bytes=len(data), sha256=sha(data))
                 for name, (mode, data) in files.items()}
    require(inventory == CONTRACT['addon_files'], 'Installed Metal or Data helper bytes changed')
    blob = addon(files)
    require(dict(bytes=len(blob), sha256=sha(blob)) == CONTRACT['outputs']['gpuaddon.bin'],
            'GPU addon differs from the pinned kernel input')
    return report


def main():
    check_current(COMPONENT)
    repo = os.environ['GITHUB_REPOSITORY']
    branch = os.environ['GITHUB_REF_NAME']
    temp = Path(os.environ['RUNNER_TEMP'])
    require(COMPONENT == CONTRACT['component'] and DATA_HELPER == CONTRACT['data_helper'],
            'Component pins disagree with the addon contract')
    restored = os.environ.get('MYRON_COMPONENT_CACHE_HIT') == 'true'
    with tempfile.TemporaryDirectory(dir=temp) as directory:
        def fetch(filename, pin, workflow, name):
            cached = temp / filename
            artifact_id = resolve(repo, branch, pin, workflow, name, cached if restored else None)
            if artifact_id is None:
                print(f'Using pinned {name} from cache')
                return cached
            dest = Path(directory) / filename
            download(repo, artifact_id, dest)
            print(f'Downloaded {name} from artifact {artifact_id}')
            return dest

        metal = fetch('myron-metal-component.zip', COMPONENT, 'myron-gpu-userspace.yml',
                      'myron-ios27-gpu-userspace-candidate')
        helper = fetch('myron-data-helper.zip', DATA_HELPER, 'myron-data-helper.yml',
                       'myron-ios27-data-helper-candidate')
        report = check_addon(metal, helper)
        for path in (metal, helper):
            if path.parent != temp:
                path.replace(temp / path.name)
        (temp / 'myron-metal-component-audit.json').write_text(json.dumps(report, indent=2) + '\n')
    print('PASS: verified Metal, Data helper and exact GPU addon')


if __name__ == '__main__':
    main()
