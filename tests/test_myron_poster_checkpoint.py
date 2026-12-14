import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('checkpoint', Path(__file__).resolve().parents[1] /
                                              'myron-runtime' / 'poster_checkpoint.py')
cp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cp)


class Files:
    def prefix(self, payload, n):
        return (payload[:n], len(payload)) if payload is not None else None

    def children(self, node):
        return node or {}


class Checkpoint(unittest.TestCase):
    def test_phone_index_and_collection_manifest_are_distinct(self):
        tree = {'Collections': {'Collection.wallpaperCollection': 1, 'Collections.plist': 2},
                'DefaultWallpapers~iphone.plist': 1}
        result = cp.phone_catalog(Files(), tree)
        self.assertEqual(result['Collections'], {'phone': False, 'generic': True})
        self.assertTrue(result['DefaultWallpapers']['phone'])
        self.assertFalse(result['Wallpapers']['generic'])

    def test_wal(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / 'test.db'
            con = sqlite3.connect(db)
            try:
                con.execute('pragma journal_mode=wal')
                con.execute('pragma wal_autocheckpoint=0')
                con.execute('create table PRIVATE_TEST(value text)')
                con.execute("insert into PRIVATE_TEST values ('private content')")
                con.execute('pragma user_version=61')
                con.commit()
                main = db.read_bytes()
                wal = Path(str(db) + '-wal').read_bytes()
            finally:
                con.close()
        read = lambda v: cp.checkpoint_info(Files(), main, v)
        good = read(wal)
        self.assertEqual(good['main']['user_version'], 0)
        self.assertEqual(good['committed_header']['user_version'], 61)
        self.assertGreater(good['last_commit'], 0)
        self.assertNotIn('private', json.dumps(good).lower())
        self.assertEqual(read(wal[:-1])['tail'], 'partial')
        self.assertNotEqual(read(wal[:-1]).get('committed_header', {}).get('user_version'), 61)
        for at, status in [(42, 'other_generation'), (78, 'checksum_stop')]:
            damaged = bytearray(wal)
            damaged[at] ^= 1
            partial = read(damaged)
            self.assertEqual(partial['tail'], status)
            self.assertNotIn('committed_header', partial)
        damaged = bytearray(wal)
        damaged[25] ^= 1
        self.assertEqual(read(damaged)['status'], 'bad_header_checksum')
        self.assertEqual(read(None)['status'], 'no_wal')
        self.assertEqual(read(b'')['status'], 'empty_wal')
        self.assertEqual(read(wal[:20])['status'], 'short_header')
        self.assertEqual(read(bytes(1048577))['status'], 'wal_over_limit')
        self.assertEqual(cp.checkpoint_info(Files(), b'', None)['status'], 'no_main_header')


if __name__ == '__main__':
    unittest.main()
