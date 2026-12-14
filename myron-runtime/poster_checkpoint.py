# SPDX-License-Identifier: MIT
"""Read-only, bounded metadata for PosterBoard. No SQL, row values or paths in the report."""
import struct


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


def checkpoint_info(fs, db, wal):
    """Only report page-one fields for a valid committed prefix. No file materialization."""
    main = fs.prefix(db, 108)
    if main is None:
        return {'status': 'main_unavailable'}
    page = _header(main[0])
    if not page:
        return {'status': 'no_main_header'}
    out = {'main': page, 'status': 'no_wal'}
    if wal is None:
        return out
    prefix = fs.prefix(wal, 32)
    if prefix is None:
        return dict(out, status='wal_unavailable')
    header, total = prefix
    out['wal_bytes'] = total
    if total == 0:
        return dict(out, status='empty_wal')
    if total > 1024 * 1024:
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
    if data is None or len(data[0]) != total or data[0][:32] != header:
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
    return dict(out, status='prefix_checked', valid_frames=valid, last_commit=commit, tail=tail)
