import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'myron-gpu'))
import fetch_package_components as components


class ComponentSelection(unittest.TestCase):
    def setUp(self):
        self.pin = dict(run=91, commit='a' * 40, artifact_sha256='b' * 64)
        self.run = dict(id=91, head_sha='a' * 40, path='.github/workflows/build.yml',
                        head_branch='phone', event='push', status='completed', conclusion='success',
                        head_repository=dict(full_name='owner/repo'))
        self.item = dict(id=32, name='candidate', expired=False, digest='sha256:' + 'b' * 64)

    def select(self, run, items):
        replies = [run, dict(artifacts=items)]
        with patch.object(components, 'api', side_effect=replies) as api:
            result = components.resolve('owner/repo', 'phone', self.pin, 'build.yml', 'candidate')
            self.assertEqual(api.call_args_list[1].args[0],
                             'repos/owner/repo/actions/runs/91/artifacts?per_page=100')
            return result

    def test_resolves_new_artifact_id_for_the_pinned_archive(self):
        items = [dict(self.item, expired=True), dict(self.item, name='different'),
                 dict(self.item, id=73, digest='sha256:' + 'c' * 64), dict(self.item, id=74)]
        self.assertEqual(self.select(self.run, items), 74)

    def test_missing_ambiguous_or_replaced_archive_is_rejected(self):
        for items in ([], [dict(self.item, expired=True)], [dict(self.item, digest=None)],
                      [dict(self.item, name='different')], [self.item, dict(self.item, id=33)]):
            with self.subTest(items=items), self.assertRaises(ValueError):
                self.select(self.run, items)

    def test_rejects_wrong_or_failed_producer(self):
        for field, value in [('id', 92), ('head_sha', '0' * 40), ('path', 'other.yml'),
                             ('head_branch', 'other'), ('event', 'pull_request'),
                             ('status', 'in_progress'), ('conclusion', 'failure'),
                             ('head_repository', dict(full_name='fork/repo'))]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.select(dict(self.run, **{field: value}), [self.item])


if __name__ == '__main__':
    unittest.main()
