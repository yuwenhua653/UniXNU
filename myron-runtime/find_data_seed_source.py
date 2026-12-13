#!/usr/bin/env python3
"""Find a native package or a retained seed from a successful build of this branch."""
import json
import os
from pathlib import Path
import subprocess

ARTIFACT = 'myron-ios27-native-continuous-input'
SEED_ARTIFACT = 'myron-retained-data-seed'
WORKFLOW = '.github/workflows/myron-device-package.yml'


def api(endpoint):
    return json.loads(subprocess.check_output(['gh', 'api', endpoint]))


def find_artifact(repository, branch, name):
    actions = f'repos/{repository}/actions'
    page = 1
    while True:
        artifacts = api(f'{actions}/artifacts?name={name}&per_page=100&page={page}')['artifacts']
        for artifact in artifacts:
            source = artifact.get('workflow_run') or {}
            if (artifact['name'] != name or artifact['expired']
                    or source.get('head_branch') != branch
                    or source['head_repository_id'] != source['repository_id']):
                continue
            run = api(f"{actions}/runs/{source['id']}")
            if (run['path'] == WORKFLOW and run['status'] == 'completed'
                    and run['conclusion'] == 'success' and run['event'] in ('push', 'workflow_dispatch')
                    and run['head_branch'] == branch and run['head_sha'] == source['head_sha']
                    and (run.get('head_repository') or {}).get('full_name', '').casefold() == repository.casefold()):
                return dict(artifact_id=artifact['id'], run_id=source['id'], commit=run['head_sha'])
        if len(artifacts) < 100:
            return None
        page += 1


def select_source(repository, branch):
    native = find_artifact(repository, branch, ARTIFACT)
    if native:
        return native
    # Older builds kept a separate, longer-lived copy of the exact same seed.
    retained = find_artifact(repository, branch, SEED_ARTIFACT)
    if retained:
        return dict(retained, seed_file='retained-data.dbr')
    raise ValueError(f'No retained {ARTIFACT} or {SEED_ARTIFACT} from a successful {WORKFLOW} build on {branch}')


if __name__ == '__main__':
    selected = select_source(os.environ['GITHUB_REPOSITORY'], os.environ['GITHUB_REF_NAME'])
    with Path(os.environ['GITHUB_OUTPUT']).open('a') as output:
        for key, value in selected.items():
            print(f'{key}={value}', file=output)
    print(f"Selected artifact {selected['artifact_id']} from run {selected['run_id']} at {selected['commit']}")
