"""Build a myron-only diagnostic for 24A446's two 7565 animation layers.

Only path offsets, SHA-256 digests and original generated PNGs enter the
kernel. The two CAML documents are read from the verified OS on the phone.
"""
import hashlib
import json
from pathlib import Path
import re
import struct
import tempfile
from urllib.parse import unquote
import xml.etree.ElementTree as ET
from xml.parsers import expat
import zlib

from wallpaper_catalog import decoded_png_shape, read_plist

SCREEN = '414w-896h@2x~iphone'
LAYERS = (('backgroundAnimationFileName', 'Background', 2),
          ('floatingAnimationFileNameKey', 'Floating', 11))
ROOT = 'Library/Wallpaper/Collections'
# A FAT image with spare room can still fail kernel placement. The 24A446
# linker needs one contiguous 16 KiB-aligned hole in __PRELINK_TEXT.
# Reserve space for both edit tables, other constants and segment alignment.
BUDGET = 64 * 1024
CAML_LIMIT = 512 * 1024
# 252 uses of 11 images on 24A446. Match MyronWallpaper.h: uint32 offset,
# uint16 span and two uint8 fields. Each table still occupies 2048 bytes.
LIMIT = 256
MAX_SPAN = 0xffff
# Match the next quoted value *inside an Expat-validated start tag* only.
ATTRIBUTE = re.compile(rb"""[^"'<>]*(?:"([^"]*)"|'([^']*)')""")


def require(ok, reason):
    if not ok:
        raise ValueError('myron 7565: ' + reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def filename(i):
    return f'myron-{i:02d}.png'


def check_point(point, name):
    require(len(point) < 220 and re.fullmatch(
        r'/' + ROOT + r'/[a-zA-Z0-9_@.~ -]+\.wallpaperCollection/Wallpapers/'
        r'7565[.a-zA-Z0-9_@~ -]*\.wallpaper/7565\.iOS_17_' +
        name + '-' + SCREEN + r'\.ca', point), 'unexpected mount point')


def image_spans(raw):
    """Return exact byte ranges for HEIC-valued attributes and text.

    Expanding an entity or normalizing CRLF before locating a value would
    invalidate the offsets used by the on-device in-place editor.
    """
    parser = expat.ParserCreate()
    parser.ordered_attributes = True
    parser.specified_attributes = True
    spans, parts = [], []

    def record(start, end, value):
        token = unquote(value.strip())
        if token.lower().endswith('.heic'):
            spans.append((start, end, token))

    def characters(value):
        parts.append((parser.CurrentByteIndex, value))

    def boundary(*_):
        if parts:
            record(parts[0][0], parser.CurrentByteIndex, ''.join(v for _, v in parts))
            parts.clear()

    def element(tag, attrs):
        boundary()
        at = parser.CurrentByteIndex + 1
        for value in attrs[1::2]:
            match = ATTRIBUTE.match(raw, at)
            require(match is not None, 'unsupported CAML attribute encoding')
            record(*match.span(match.lastindex), value)
            at = match.end()

    parser.StartElementHandler = element
    parser.EndElementHandler = boundary
    parser.CharacterDataHandler = characters
    parser.CommentHandler = parser.ProcessingInstructionHandler = boundary
    parser.StartCdataSectionHandler = parser.EndCdataSectionHandler = boundary
    parser.EntityDeclHandler = lambda *_: require(False, 'unsupported CAML entity declaration')
    parser.Parse(raw, True)
    return spans


def inspect(root, directory, layer, name, count):
    point = '/' + directory.relative_to(root).as_posix()
    check_point(point, name)
    main = directory / 'main.caml'
    require(main.resolve(strict=True) == main and (directory/'assets').resolve(strict=True) == directory/'assets',
            'linked animation')
    raw = main.read_bytes()
    require(0 < len(raw) <= CAML_LIMIT, 'invalid main.caml size')
    refs = layer['references']['main.caml']
    expected = sorted(refs['local'])
    require(refs['xml'] and not refs['missing_relative'] and len(expected) == count and
            sorted(layer['decoded_images']) == expected, 'unverified images')
    actual = {'assets/' + p.name for p in (directory/'assets').iterdir() if p.is_file() and not p.is_symlink()}
    require(set(expected) <= actual, 'case or path differs from sealed assets')
    # Background variants get distinct original artwork. The transparent
    # floating placeholders deliberately carry no donor pixels.
    dark = [i for i, path in enumerate(expected) if 'dark' in path.lower()]
    light = [i for i, path in enumerate(expected) if 'light' in path.lower()]
    # An unlabeled pair remains useful for a decode diagnostic. Bind a
    # stable art variant to each sorted path, without assuming system mode.
    dark_index = dark[0] if len(dark)==1 else 1-light[0] if len(light)==1 else 1
    edits = []
    output, cursor = bytearray(), 0
    for a, b, token in image_spans(raw):
        path = token.lstrip('/')
        require(path in expected, 'unknown HEIC reference')
        i = expected.index(path)
        slash = int(token.startswith('/'))
        require(a >= cursor and b <= len(raw), 'overlapping CAML references')
        require(b-a >= len(filename(i)) + slash, 'insufficient in-place replacement space')
        require(b-a <= MAX_SPAN, 'CAML reference exceeds uint16 length')
        edits.append([a, b-a, i, slash])
        output.extend(raw[cursor:a])
        output.extend(('/'*slash + filename(i)).encode())
        cursor = b
    output.extend(raw[cursor:])
    require(len(edits) <= LIMIT, f'{name} edit limit exceeded ({len(edits)}/{LIMIT})')
    require({e[2] for e in edits} == set(range(count)), f'{name} incomplete image coverage')
    # Reparse independently. An identifier or a comment containing ".HEIC"
    # is not a file reference. Check complete values and URL prefixes instead.
    found = []
    for node in ET.fromstring(output).iter():
        for value in (*node.attrib.values(), node.text or '', node.tail or ''):
            token = unquote(value.strip())
            require(not re.search(r'\.heic(?:[?#]|$)', token, re.I), f'{name} unresolved HEIC reference')
            if token.lstrip('/').startswith('myron-'):
                found.append(token)
    wanted = ['/'*slash + filename(i) for _, _, i, slash in edits]
    require(sorted(found) == sorted(wanted), f'{name} rewritten CAML reference mismatch')
    return dict(point=point, length=len(raw), before=sha(raw), after=sha(output),
                edits=edits, dark=dark_index if count == 2 else 0)


def plan_overlay(os_root, report, path):
    """Run during the existing, read-only OS audit. Keep no donor bytes."""
    root = Path(os_root).resolve()
    require(report['fallback'] == 'iPhone11,8' and str(report['wallpaper_id']) == '7565'
            and report['logical_screen_class'] == SCREEN, 'wrong phone default')
    names = {key: report['layers'][key]['name'] for key, _, _ in LAYERS}
    matches = []
    for m in (root/ROOT).glob('*.wallpaperCollection/Wallpapers/*.wallpaper/Wallpaper.plist'):
        if not all((m.parent / n / 'main.caml').is_file() for n in names.values()):
            continue
        item = read_plist(m)
        if (item['identifier'] == report['wallpaper_id'] and item['logicalScreenClass'] == SCREEN and
                read_plist(m.parents[2]/'WallpaperCollection.plist')['identifier'] == report['collection_id'] and
                all(item['assets']['lockAndHome']['default'][k] == v for k,v in names.items())):
            matches.append(m.parent)
    require(len(matches) == 1, 'missing or ambiguous animation directory')
    layers = [inspect(root, matches[0]/names[key], report['layers'][key], name, count)
              for key, name, count in LAYERS]
    data = json.dumps(layers, sort_keys=True, separators=(',', ':')).encode()
    with Path(path).open('xb') as fh:
        fh.write(data)
    return dict(plan_sha256=sha(data), variants=[2,11], packaged_donor_files=0)


def transparent():
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag+data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 16,16,8,6,0,0,0)) +
            chunk(b'IDAT', zlib.compress(bytes(16*(1+16*4)), 9)) + chunk(b'IEND', b''))


def images():
    from myron_wallpaper_art import wallpaper_png
    pngs = (wallpaper_png(dark=False), wallpaper_png(dark=True), transparent())
    require(pngs[0] != pngs[1] and sum(map(len, pngs)) <= BUDGET, 'invalid art or over budget')
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)/'check.png'
        for i, data in enumerate(pngs):
            p.write_bytes(data)
            shape = decoded_png_shape(p)
            require(shape == (dict(width=828,height=1792,color_type=2) if i < 2 else
                              dict(width=16,height=16,color_type=6)) and data[24] == 8 and data[28] == 0,
                    'unexpected PNG shape, alpha or depth')
    return pngs


def inputs(path):
    data = Path(path).read_bytes()
    require(len(data) <= 32768, 'oversize plan')
    layers = json.loads(data)
    require(len(layers) == 2, 'incomplete pair')
    for layer, (_, name, count) in zip(layers, LAYERS):
        check_point(layer['point'], name)
        require(all(re.fullmatch('[0-9a-f]{64}', layer[k]) for k in ('before','after')) and
                type(layer['length']) is int and 0 < layer['length'] <= CAML_LIMIT and
                type(layer['dark']) is int and layer['dark'] in (0,1) and
                count <= len(layer['edits']) <= LIMIT, 'invalid layer')
        cursor, ids = 0, set()
        for start, size, index, slash in layer['edits']:
            require(all(type(v) is int for v in (start, size, index, slash)) and 0 <= index < count and
                    slash in (0,1) and start >= cursor and len(filename(index)) + slash <= size <= MAX_SPAN and
                    start + size <= layer['length'],
                    'invalid edit')
            cursor = start + size
            ids.add(index)
        require(ids == set(range(count)), 'missing image slot')
    require(Path(layers[0]['point']).parent == Path(layers[1]['point']).parent, 'mixed wallpapers')
    pngs = images()
    identity = sha(data + b''.join(pngs))
    base = '/private/var/ngpu/myron-wallpaper-' + identity[:16]
    return layers, pngs, base


def constants(path):
    layers, pngs, base = inputs(path)
    # Numeric arrays avoid C string-length diagnostics, assembler paths,
    # writable data sections and extra fixups in the linked kernel.
    lines = []
    for name, png in zip(('light','dark','clear'), pngs):
        lines.append(f'static const uint8_t myron_wp_{name}[{len(png)}] = {{')
        for at in range(0, len(png), 32):
            lines.append(','.join(map(str,png[at:at+32]))+',')
        lines.append('};')
    lines.append('static const struct myron_wp_layer myron_wp_layers[2]={')
    for layer, tag in zip(layers, 'BF'):
        lines.append('{.point=' + json.dumps(layer['point']) + ',.source=' + json.dumps(base+'/'+tag) + ',')
        for key in ('before','after'):
            lines.append('.' + key + '={' + ','.join(map(str, bytes.fromhex(layer[key]))) + '},')
        lines.append(f".length={layer['length']},.dark={layer['dark']},.count={len(layer['edits'])},.edits={{")
        for edit in layer['edits']:
            lines.append('{'+','.join(map(str, edit))+'},')
        lines.append('}},')
    lines.append('};')
    return '\n'.join(lines)


def integrate(source, path):
    header = Path(__file__).with_name('MyronWallpaper.h').read_text()
    def replace(old, new):
        nonlocal source
        require(source.count(old) == 1, 'installer boundary changed')
        source = source.replace(old, new)
    hook = 'static void\nnative_gpu_addon_prepare(proc_t p,user_addr_t scratch)'
    replace(hook, header.replace('/* MYRON_WALLPAPER_CONSTANTS */', constants(path)) + '\n' + hook)
    call = '    native_gpu_addon_prepare(p,(user_addr_t)scratch);'
    replace(call, call + '\n    if(native_gpu_addon_stage==5 && !native_gpu_addon_status)'
            'myron_wp_prepare(p,(user_addr_t)scratch);')
    line = 'cache_policy=disabled\\n",\n        native_gpu_addon_stage,'
    replace(line, line.replace(r'disabled\n', r'disabled\n[myron wallpaper] err=%d B=%d/%d F=%d/%d\n'))
    replace('native_gpu_addon3_stage,native_gpu_addon3_status);\n    return n<0',
            'native_gpu_addon3_stage,native_gpu_addon3_status,myron_wp_error,myron_wp_stage[0],'
            'myron_wp_status[0],myron_wp_stage[1],myron_wp_status[1]);\n    return n<0')
    return source


def verify_linked(kernel, path):
    layers, pngs, base = inputs(path)
    raw = Path(kernel).read_bytes()
    require(all(blob in raw for blob in (*pngs, (base+'/B').encode(), (base+'/F').encode(),
        b'[myron wallpaper]', *(row['point'].encode() for row in layers),
        *(bytes.fromhex(row['after']) for row in layers))), 'final kernel missing overlay')
    return dict(plan_sha256=sha(Path(path).read_bytes()), png_bytes=sum(map(len,pngs)),
                artwork_sha256=[sha(p) for p in pngs], linked=True, device_tested=False)
