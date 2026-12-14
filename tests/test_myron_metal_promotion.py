import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'myron-gpu'))
import promote_metal as promote
import metal_source_binding as binding
from audit_userspace_artifact import sha


class MetalPromotion(unittest.TestCase):
    def setUp(self):
        self.commit = 'a' * 40
        self.run = dict(id=11, head_sha=self.commit, path='.github/workflows/myron-gpu-userspace.yml',
                        head_branch='codex/myron-iphone27', event='push', status='completed',
                        conclusion='success', repository=dict(id=7),
                        head_repository=dict(id=7, full_name='yuwenhua653/UniXNU'))
        self.item = dict(name=promote.ARTIFACT_NAME, digest='sha256:' + 'b' * 64, expired=False,
                         workflow_run=dict(id=11, head_sha=self.commit, head_branch=self.run['head_branch'],
                                           repository_id=7, head_repository_id=7))
        self.old = copy.deepcopy(promote.CONTRACT)
        self.old['component'].pop('source_manifest_sha256', None)
        self.new = copy.deepcopy(self.old)
        self.new['component'] = self.select(self.run, [self.item])
        self.new['component']['source_manifest_sha256'] = 'd' * 64
        for key in (promote.PLUGIN, promote.TURNIP):
            self.new['addon_files'][key]['sha256'] = sha(key.encode())

    def select(self, run, items):
        return promote.producer_pin(run, dict(artifacts=items), 11, self.commit)

    def test_receipt_requires_run_commit_repo_artifact_and_digest(self):
        self.assertEqual(self.select(self.run, [self.item])['artifact_sha256'], 'b' * 64)
        for run, items in ((dict(self.run, conclusion='failure'), [self.item]), (dict(self.run, head_sha='c'*40), [self.item]),
                           (self.run, [self.item, self.item]), (self.run, [dict(self.item, expired=True)]),
                           (self.run, [dict(self.item, digest='sha256:')]),
                           (self.run, [dict(self.item, workflow_run=dict(self.item['workflow_run'], id=12))])):
            with self.subTest(run=run, items=items), self.assertRaises(ValueError):
                self.select(run, items)

    def test_refuses_previous_frontend_turnip_helper_or_apple_identity(self):
        self.assertEqual(promote.contract_from_report(self.new, self.old), self.new)
        for key in (promote.PLUGIN, promote.TURNIP, 'addons/myron-data-grow'):
            candidate = copy.deepcopy(self.new)
            candidate['addon_files'][key]['sha256'] = (self.old['addon_files'][key]['sha256']
                                                      if key != 'addons/myron-data-grow' else '0' * 64)
            with self.subTest(key=key), self.assertRaises(ValueError):
                promote.contract_from_report(candidate, self.old)
        with self.assertRaises(ValueError):
            promote.contract_from_report(dict(self.new, original_modules=[]), self.old)

    def test_changed_source_or_unpromoted_contract_is_rejected(self):
        with tempfile.TemporaryDirectory() as work, patch.object(binding, 'recipe_paths', return_value=['input.c']):
            root = Path(work)
            (root / 'input.c').write_bytes(b'first')
            pin = dict(source_manifest_sha256='d' * 64, recipe_sha256=binding.recipe_digest(root))
            binding.check_current(pin, root)
            with self.assertRaises(ValueError):
                binding.check_current(self.old['component'], root)
            (root / 'input.c').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                binding.check_current(pin, root)

    def test_publishing_stale_result_leaves_existing_file_untouched(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'contract.json'
            path.write_text(json.dumps(self.old))
            promote.publish(path, self.old, self.new)
            saved = path.read_bytes()
            self.assertEqual(json.loads(saved), self.new)
            with self.assertRaises(ValueError):
                promote.publish(path, self.old, self.new)
            self.assertEqual(path.read_bytes(), saved)


if __name__ == '__main__':
    unittest.main()
