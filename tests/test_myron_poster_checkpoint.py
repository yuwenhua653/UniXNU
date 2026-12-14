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
    @unittest.skipUnless(hasattr(sqlite3.Connection, 'deserialize'), 'SQLite deserialize unavailable')
    def test_24a446_inventory_checks_only_committed_model(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / 'model.db'
            con = sqlite3.connect(db)
            try:
                con.execute('pragma page_size=4096')
                con.execute('pragma journal_mode=wal')
                con.execute('pragma wal_autocheckpoint=0')
                con.execute('begin')
                for name in cp.TABLES:
                    con.execute(f'create table {name}(key text, value text)')
                con.execute("insert into posterMetadata values('private_key','private_value')")
                con.execute("insert into posterMetadata values('version','2')")
                con.commit()
                main = db.read_bytes()
                path = Path(str(db) + '-wal')
                wal = path.read_bytes()
                read = lambda w: cp.checkpoint_info(Files(), main, w)
                report = read(wal)
                self.assertEqual(report['committed_header']['user_version'], 0)
                self.assertEqual(report['model'], dict(status='checked', tables_match=True,
                                 missing=[], extra_count=0, version='matches_2',
                                 quick_check='ok', poster_rows='empty'))
                self.assertFalse(read(None)['model']['tables_match'])
                self.assertNotIn('private', json.dumps(report))
                con.execute("update posterMetadata set value='private' where key='version'")
                con.commit()
                changed = path.read_bytes()
                self.assertEqual(read(changed)['model']['version'], 'other')
                self.assertEqual(read(changed[:-1])['model'], report['model'])
                # Make the last frame checksum-valid but uncommitted.
                frame = bytearray(changed[len(wal):])
                self.assertEqual(len(frame), 4096 + 24)
                frame[4:8] = bytes(4)
                order = '>' if wal[3] & 1 else '<'
                prev = cp.struct.unpack_from('>II', wal, len(wal) - 4096 - 8)
                sums = cp._checksum(frame[:8] + frame[24:], order, prev)
                cp.struct.pack_into('>II', frame, 16, *sums)
                pending = read(wal + frame)
                self.assertEqual(pending['valid_frames'], pending['last_commit'] + 1)
                self.assertEqual(pending['model'], report['model'])
                con.execute("insert into poster values ('private_id', 'private_payload')")
                con.commit()
                inserted = path.read_bytes()
                live = read(inserted)
                self.assertEqual(live['model']['poster_rows'], 'present')
                self.assertEqual(read(inserted[:-1])['model']['poster_rows'], 'empty')
                self.assertNotIn('private', json.dumps(live))
                con.execute('drop table posterRoles')
                con.execute('create table private_test(k)')
                con.execute("insert into posterMetadata values('version', '2')")
                con.commit()
                mixed = read(path.read_bytes())
                self.assertEqual(mixed['model'], dict(status='checked', tables_match=False,
                                 missing=['posterRoles'], extra_count=1, version='duplicate'))
                self.assertNotIn('private', json.dumps(mixed))
                con.execute("delete from posterMetadata where key='version'")
                con.commit()
                self.assertEqual(read(path.read_bytes())['model']['version'], 'missing')
            finally:
                con.close()
            standalone = db.read_bytes()
            self.assertEqual(cp.checkpoint_info(Files(), standalone, b'')['model']['version'], 'missing')
            self.assertEqual(cp.checkpoint_info(Files(), standalone, None, journal=True)['model'],
                             {'status': 'rollback_journal_present'})
            self.assertEqual(cp.checkpoint_info(Files(), standalone + bytes(cp.LIMIT), None)['model'],
                             {'status': 'snapshot_over_limit'})

    @unittest.skipUnless(hasattr(sqlite3.Connection, 'deserialize'), 'SQLite deserialize unavailable')
    def test_view_cannot_supply_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / 'view.db'
            con = sqlite3.connect(db)
            try:
                con.execute("create view posterMetadata as select 'version' as key, '2' as value")
            finally:
                con.close()
            result = cp.checkpoint_info(Files(), db.read_bytes(), None)
            self.assertEqual(result['model']['version'], 'no_table')
            self.assertIn('posterMetadata', result['model']['missing'])

    @unittest.skipUnless(hasattr(sqlite3.Connection, 'deserialize'), 'SQLite deserialize unavailable')
    def test_corrupt_poster_is_not_reported_as_empty(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / 'broken.db'
            con = sqlite3.connect(db)
            try:
                for name in cp.TABLES:
                    con.execute(f'create table {name}(key text, value text)')
                con.execute("insert into posterMetadata values('version','2')")
                con.commit()
                root = con.execute("select rootpage from sqlite_master where name='poster'").fetchone()[0]
                size = con.execute('pragma page_size').fetchone()[0]
            finally:
                con.close()
            data = bytearray(db.read_bytes())
            data[(root - 1) * size] = 0
            model = cp.checkpoint_info(Files(), bytes(data), None)['model']
            self.assertEqual(model['version'], 'matches_2')
            self.assertIn(model['quick_check'], ('failed', 'unavailable'))
            self.assertNotIn('poster_rows', model)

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
        class Grew(Files):
            def prefix(self, payload, n):
                data, total = super().prefix(payload, n)
                return data, total + int(payload is wal and n > 32)
        self.assertEqual(cp.checkpoint_info(Grew(), main, wal)['status'], 'wal_unavailable')
        self.assertEqual(read(None)['status'], 'no_wal')
        self.assertEqual(read(b'')['status'], 'empty_wal')
        self.assertEqual(read(wal[:20])['status'], 'short_header')
        self.assertEqual(read(bytes(1048577))['status'], 'wal_over_limit')
        self.assertEqual(cp.checkpoint_info(Files(), b'', None)['status'], 'no_main_header')


if __name__ == '__main__':
    unittest.main()
