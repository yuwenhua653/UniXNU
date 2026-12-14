# SPDX-License-Identifier: MIT
"""Bounded PosterBoard diagnostics. No SQL, row values or paths in the report."""
import struct

LIMIT = 1024 * 1024
TABLES = ('poster', 'posterMetadata', 'posterAttributes', 'posterRoles', 'posterRoleMembership')


def phone_catalog(fs, wallpaper):
    top = fs.children(wallpaper)
    collections = fs.children(top.get('Collections'))
    result = {}
    for base, parent in (('DefaultWallpapers', top), ('Collections', collections), ('Wallpapers', top)):
        phone, generic = base + '~iphone.plist', base + '.plist'
        result[base] = {'phone': phone in parent, 'generic': generic in parent}
    return result


def _be(data, offset):
    return struct.unpack_from('>I', data, offset)[0]


def _checksum(data, endian, state=(0, 0)):
    a, b = state
    for x, y in struct.iter_unpack(endian + 'II', data):
        a = (a + x + b) & 0xffffffff
        b = (b + y + a) & 0xffffffff
    return a, b


def _header(page):
    if len(page) < 108 or page[:16] != b'SQLite format 3\x00':
        return None
    size = int.from_bytes(page[16:18], 'big')
    if size == 1:
        size = 65536
    if size < 512 or size > 65536 or size & (size - 1):
        return None
    return dict(page_size=size, schema_cookie=_be(page, 40), schema_format=_be(page, 44),
                user_version=_be(page, 60), root_type=page[100],
                root_cells=int.from_bytes(page[103:105], 'big'))


def _model(image):
    """Compare the 24A446 table inventory and version marker in isolated RAM."""
    try:
        import sqlite3
    except ImportError:
        return {'status': 'sqlite_unavailable'}
    if not hasattr(sqlite3.Connection, 'deserialize'):
        return {'status': 'deserialize_unavailable'}
    if image[18:20] not in (b'\x01\x01', b'\x02\x02'):
        return {'status': 'unsupported_header'}
    # deserialize cannot open WAL-mode databases. Only this private copy
    # contains the applied frames and may be treated as a standalone file.
    image[18:20] = b'\x01\x01'
    con = None
    try:
        con = sqlite3.connect(':memory:', cached_statements=0)
        con.deserialize(bytes(image))
        con.execute('PRAGMA trusted_schema=OFF')
        con.execute('PRAGMA temp_store=MEMORY')
        con.execute('PRAGMA query_only=ON')
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, LIMIT)
        con.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        con.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 128)
        budget = iter(range(500))
        con.set_progress_handler(lambda: next(budget, None) is None, 1000)
        # Exclude views and virtual tables from metadata reads. Only issue
        # constant queries, and never return arbitrary names or contents.
        tables = dict(con.execute(
            "SELECT name, rootpage FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' LIMIT 129"))
        if len(tables) > 128:
            return {'status': 'too_many_tables'}
        result = dict(status='checked', tables_match=set(tables) == set(TABLES),
                      missing=[name for name in TABLES if name not in tables],
                      extra_count=len(set(tables) - set(TABLES)), version='no_table')
        if 'posterMetadata' not in tables:
            return result
        if not tables['posterMetadata']:
            return dict(result, version='not_stored')

        # Restrict checks to the known, ordinary tables. Do not treat an
        # unreadable/unknown schema or a failed check as an empty store.
        known = result['tables_match'] and all(tables.values())

        def allow(action, table, column, database, context):
            if context is None and (action == sqlite3.SQLITE_SELECT or
                    (action == sqlite3.SQLITE_READ and database == 'main' and
                     ((table == 'posterMetadata' and column in ('key', 'value')) or
                      (known and table == 'poster' and column == ''))) or
                    (known and action == sqlite3.SQLITE_PRAGMA and database == 'main' and
                     table == 'quick_check' and column == '1')):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        con.set_authorizer(allow)
        try:
            values = list(con.execute(
                "SELECT CAST(m.value AS TEXT) = '2' FROM main.posterMetadata AS m "
                "WHERE m.key = 'version' LIMIT 2"))
        except sqlite3.Error:
            return dict(result, version='unreadable')
        result['version'] = ('missing' if not values else 'duplicate' if len(values) > 1
                             else 'matches_2' if values[0][0] == 1 else 'other')
        if known:
            try:
                # Do not return SQLite diagnostics, which may include row
                # contents or names. A setup message alone is inconclusive.
                ok = con.execute('PRAGMA main.quick_check(1)').fetchall() == [('ok',)]
                result['quick_check'] = 'ok' if ok else 'failed'
            except sqlite3.Error:
                result['quick_check'] = 'unavailable'
                return result
            if ok:
                try:
                    row = con.execute('SELECT 1 FROM main.poster LIMIT 1').fetchone()
                    result['poster_rows'] = 'present' if row else 'empty'
                except sqlite3.Error:
                    result['poster_rows'] = 'unavailable'
        return result
    except (sqlite3.Error, ValueError, OverflowError):
        return {'status': 'schema_unavailable'}
    finally:
        if con is not None:
            con.close()


def _snapshot(fs, db, main, size, wal, commit, pages):
    total = main[1]
    if total > LIMIT or pages > LIMIT // size:
        return {'status': 'snapshot_over_limit'}
    if not total or total % size or not pages:
        return {'status': 'incomplete_snapshot'}
    raw = fs.prefix(db, total)
    if raw is None or raw[1] != total or len(raw[0]) != total or raw[0][:108] != main[0]:
        return {'status': 'main_changed'}
    image = bytearray(raw[0][:pages * size])
    present = len(image) // size
    image.extend(bytes(pages * size - len(image)))
    added = set()
    for i in range(commit):
        pos = 32 + i * (size + 24)
        number = _be(wal, pos)
        if number <= pages:
            image[(number - 1) * size:number * size] = wal[pos + 24:pos + 24 + size]
            if number > present:
                added.add(number)
    if present + len(added) != pages or (_header(image) or {}).get('page_size') != size:
        return {'status': 'incomplete_snapshot'}
    return _model(image)


def checkpoint_info(fs, db, wal, *, journal=False):
    """Inspect a stable APFS checkpoint. Never open the phone database with SQLite."""
    main = fs.prefix(db, 108)
    if main is None:
        return {'status': 'main_unavailable'}
    page = _header(main[0])
    if not page:
        return {'status': 'no_main_header'}
    out = {'main': page, 'status': 'no_wal'}
    def finish(buf=b'', commit=0):
        if journal:
            out['model'] = {'status': 'rollback_journal_present'}
        else:
            size = page['page_size']
            out['model'] = _snapshot(fs, db, main, size, buf, commit,
                                     out.get('committed_pages', main[1] // size))
        return out

    if wal is None:
        return finish()
    prefix = fs.prefix(wal, 32)
    if prefix is None:
        return dict(out, status='wal_unavailable')
    header, total = prefix
    out['wal_bytes'] = total
    if total == 0:
        out['status'] = 'empty_wal'
        return finish()
    if total > LIMIT:
        return dict(out, status='wal_over_limit')
    if len(header) < 32:
        return dict(out, status='short_header')
    magic, version, size = struct.unpack_from('>III', header)
    if magic not in (0x377f0682, 0x377f0683) or version != 3007000 or size != page['page_size']:
        return dict(out, status='unexpected_header')
    endian = '>' if magic & 1 else '<'
    rolling = _checksum(header[:24], endian)
    if rolling != struct.unpack_from('>II', header, 24):
        return dict(out, status='bad_header_checksum')
    data = fs.prefix(wal, total)
    if data is None or data[1] != total or len(data[0]) != total or data[0][:32] != header:
        return dict(out, status='wal_unavailable')
    buf = memoryview(data[0])
    valid = commit = 0
    first = page
    tail = 'partial' if (total - 32) % (size + 24) else 'end'
    for pos in range(32, total - size - 23, size + 24):
        frame = buf[pos:pos + 24]
        number, pages = struct.unpack_from('>II', frame)
        if not number or frame[8:16] != header[16:24]:
            tail = 'other_generation'
            break
        body = buf[pos + 24:pos + 24 + size]
        rolling = _checksum(body, endian, _checksum(frame[:8], endian, rolling))
        if rolling != struct.unpack_from('>II', frame, 16):
            tail = 'checksum_stop'
            break
        valid += 1
        if number == 1:
            first = _header(body)
        if pages:
            commit = valid
            out.update(committed_pages=pages, committed_header=first)
    # Stale tails are possible after WAL reuse. This is neither an integrity
    # check of the whole database nor evidence that migration succeeded.
    out.update(status='prefix_checked', valid_frames=valid, last_commit=commit, tail=tail)
    if not commit and tail != 'end':
        return out
    return finish(buf, commit)
