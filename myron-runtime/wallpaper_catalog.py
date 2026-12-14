"""Check the default layered wallpaper on the read-only N104 OS volume."""
from collections import Counter
import plistlib
import re
import struct
import subprocess
import tempfile
from urllib.parse import unquote
import xml.etree.ElementTree as ET
from xml.parsers.expat import ExpatError
import zlib
from pathlib import Path


def read_plist(path):
    with path.open('rb') as stream:
        return plistlib.load(stream)


def inspect_phone_index(directory, stem, *, collection_id=None):
    """Report both filenames. The first present file is a candidate, not an observed open."""
    report = {'candidate': None, 'files': {}}
    for suffix in ('~iphone.plist', '.plist'):
        name = stem + suffix
        entry = report['files'][name] = {}
        try:
            value = read_plist(directory / name)
        except FileNotFoundError:
            entry['status'] = 'missing'
            continue
        except OSError:
            entry['status'] = 'unreadable'
        except (plistlib.InvalidFileException, ExpatError, ValueError, TypeError, OverflowError):
            entry['status'] = 'invalid_plist'
        else:
            entry['status'] = 'parsed'
            if collection_id is not None:
                order = value.get('order') if isinstance(value, dict) else None
                if isinstance(order, list) and all(isinstance(item, str) for item in order):
                    entry['order_count'] = len(order)
                    entry['order_has_default'] = collection_id in order
                else:
                    entry['status'] = 'unrecognized_order'
        if report['candidate'] is None:
            report['candidate'] = name
    return report


def verify_default_wallpaper(os_root, fallback, *, artwork=None, inspect_layers=False, decode_images=False):
    root = Path(os_root) / 'Library/Wallpaper'
    defaults_file = root / 'DefaultWallpapers~iphone.plist'
    try:
        defaults = read_plist(defaults_file)
    except FileNotFoundError:
        defaults_file = root / 'DefaultWallpapers.plist'
        defaults = read_plist(defaults_file)
    target = defaults[fallback]['default'] if fallback in defaults else defaults['default']
    identifier = target['wallpaperIdentifier']
    collection_id = target['collectionIdentifier']
    for catalog in (root / 'Collections').glob('*.wallpaperCollection/WallpaperCollection.plist'):
        collection = read_plist(catalog)
        if collection['identifier'] != collection_id or identifier not in collection['order']:
            continue
        for manifest in (catalog.parent / 'Wallpapers').glob('*.wallpaper/Wallpaper.plist'):
            wallpaper = read_plist(manifest)
            if wallpaper['identifier'] != identifier:
                continue
            screen_class = wallpaper['logicalScreenClass']
            if artwork is not None:
                match = re.fullmatch(r'([0-9]+)w-([0-9]+)h@([1-9][0-9]*)x~iphone', screen_class)
                if not match:
                    continue
                _, height, scale = map(int, match.groups())
                if (scale, height * scale) != (artwork['artwork-scale-factor'], artwork['artwork-device-subtype']):
                    continue
            layers = wallpaper['assets']['lockAndHome']['default']
            inspected = {}
            for key in ('backgroundAnimationFileName', 'floatingAnimationFileNameKey'):
                name = layers[key]
                if not name or Path(name).name != name or not (manifest.parent / name / 'main.caml').is_file():
                    raise ValueError(f'Incomplete donor wallpaper {identifier}: {key}')
                if inspect_layers or decode_images:
                    directory = manifest.parent / name
                    inspected[key] = inspect_layer(directory)
                    if artwork is not None or decode_images:
                        main = inspected[key]['references']['main.caml']
                        if not main.get('xml') or main.get('missing_relative') or not main.get('local'):
                            raise ValueError(f'Unresolved images in {name}/main.caml')
                        if decode_images:
                            inspected[key]['decoded_images'] = decode_layer(directory, main['local'])
            result = dict(fallback=fallback, collection_id=collection_id, wallpaper_id=identifier,
                          logical_screen_class=wallpaper['logicalScreenClass'])
            # A collection's own manifest does not establish that WallpaperKit
            # can discover it through the top-level phone index. Report unknown
            # OS layouts separately from the strict asset/geometry checks.
            result['catalog'] = {
                'defaults': defaults_file.name,
                'collections': inspect_phone_index(root / 'Collections', 'Collections',
                                                   collection_id=collection_id),
                'wallpapers': inspect_phone_index(root, 'Wallpapers'),
            }
            if inspect_layers or decode_images:
                result['layers'] = inspected
            return result
    raise ValueError(f'Donor has no default wallpaper {collection_id}/{identifier} for {fallback}, artwork={artwork}')


def decoded_png_shape(path):
    """Require a complete, CRC-checked PNG and a valid decompressed pixel stream."""
    size = path.stat().st_size
    if not 45 <= size <= 128 * 1024**2:
        raise ValueError('Invalid decoded PNG size')
    data = path.read_bytes()
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('Invalid decoded PNG signature')
    at = 8
    shape = None
    pixels = zlib.decompressobj()
    raw_bytes = 0
    while at + 12 <= size:
        length, kind = struct.unpack_from('>I4s', data, at)
        stop = at + 8 + length
        if stop + 4 > size:
            break
        chunk = data[at + 8:stop]
        if zlib.crc32(chunk, zlib.crc32(kind)) != struct.unpack_from('>I', data, stop)[0]:
            raise ValueError('Invalid decoded PNG checksum')
        if at == 8:
            if kind != b'IHDR' or length != 13:
                break
            width, height, depth, color, comp, filt, interlace = struct.unpack('>IIBBBBB', chunk)
            channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
            if not channels or not (0 < width <= 8192 and 0 < height <= 8192) or comp or filt or interlace > 1:
                break
            shape = {'width': width, 'height': height, 'color_type': color}
        elif kind == b'IDAT':
            raw_bytes += len(pixels.decompress(chunk, 128 * 1024**2 + 1 - raw_bytes))
            if raw_bytes > 128 * 1024**2 or pixels.unused_data:
                raise ValueError('Invalid decoded PNG pixel size')
        elif kind == b'IEND':
            if length or stop + 4 != size or not pixels.eof or not raw_bytes:
                break
            if not interlace and raw_bytes != height * (1 + (width * channels * depth + 7) // 8):
                break
            return shape
        at = stop + 4
    raise ValueError('Incomplete decoded PNG pixels')


def decode_layer(directory, names):
    """Decode the original CAML-selected images using macOS ImageIO via sips."""
    decoded = {}
    with tempfile.TemporaryDirectory() as temp:
        for name in names:
            source = (directory / name).resolve(strict=True)
            if not source.is_relative_to(directory.resolve()) or source.suffix.lower() not in {'.heic', '.heif', '.png', '.jpg', '.jpeg'}:
                raise ValueError(f'Unexpected wallpaper image {name}')
            out = Path(temp) / 'pixels.png'
            subprocess.run(['/usr/bin/sips', '-s', 'format', 'png', str(source), '--out', str(out)],
                           check=True, capture_output=True, timeout=90)
            decoded[name] = decoded_png_shape(out)
            out.unlink()
    return decoded


def inspect_layer(directory):
    """Summarize the actual resources of this system animation, including CAML references."""
    suffixes = {'.heic', '.heif', '.png', '.jpg', '.jpeg', '.avif', '.ktx', '.ktx2',
                '.car', '.mov', '.mp4', '.astc', '.pdf', '.lzfse'}
    files = {p.relative_to(directory).as_posix() for p in directory.rglob('*') if p.is_file()}
    inventory = Counter(Path(name).suffix.lower() or '(none)' for name in files)
    refs = {}
    for name in sorted(n for n in files if n.endswith(('.caml', '.xml'))):
        try:
            root = ET.parse(directory/name).getroot()
        except ET.ParseError:
            refs[name] = {'xml': False}
            continue
        local, unresolved, missing_relative = set(), set(), set()
        for node in root.iter():
            for value in (*node.attrib.values(), node.text or ''):
                stripped = unquote(value.strip()).lstrip('/')
                if len(stripped) > 512 or Path(stripped).suffix.lower() not in suffixes:
                    continue
                if stripped in files:
                    local.add(stripped)
                elif (Path(name).parent/stripped).as_posix() in files:
                    local.add((Path(name).parent/stripped).as_posix())
                else:
                    unresolved.add(stripped)
                    if stripped.startswith('assets/'):
                        missing_relative.add(stripped)
        refs[name] = {'xml': True, 'local': sorted(local), 'other': sorted(unresolved),
                      'missing_relative': sorted(missing_relative)}
    return {'name': directory.name, 'file_types': dict(sorted(inventory.items())), 'references': refs}
