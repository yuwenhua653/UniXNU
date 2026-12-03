"""Check the default layered wallpaper on the read-only N104 OS volume."""
from collections import Counter
import plistlib
import xml.etree.ElementTree as ET
from pathlib import Path


def read_plist(path):
    with path.open('rb') as stream:
        return plistlib.load(stream)


def verify_default_wallpaper(os_root, fallback, *, inspect_layers=False):
    root = Path(os_root) / 'Library/Wallpaper'
    defaults = read_plist(root / 'DefaultWallpapers~iphone.plist')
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
            layers = wallpaper['assets']['lockAndHome']['default']
            inspected = {}
            for key in ('backgroundAnimationFileName', 'floatingAnimationFileNameKey'):
                name = layers[key]
                if not name or Path(name).name != name or not (manifest.parent / name / 'main.caml').is_file():
                    raise ValueError(f'Incomplete donor wallpaper {identifier}: {key}')
                if inspect_layers:
                    inspected[key] = inspect_layer(manifest.parent / name)
            result = dict(fallback=fallback, collection_id=collection_id, wallpaper_id=identifier,
                          logical_screen_class=wallpaper['logicalScreenClass'])
            if inspect_layers:
                result['layers'] = inspected
            return result
    raise ValueError(f'Donor has no default wallpaper {collection_id}/{identifier} for {fallback}')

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
        local, unresolved = set(), set()
        for node in root.iter():
            for value in (*node.attrib.values(), node.text or ''):
                stripped = value.strip().lstrip('/')
                if len(stripped) > 512 or Path(stripped).suffix.lower() not in suffixes:
                    continue
                if stripped in files:
                    local.add(stripped)
                elif (Path(name).parent/stripped).as_posix() in files:
                    local.add((Path(name).parent/stripped).as_posix())
                else:
                    unresolved.add(stripped)
        refs[name] = {'xml': True, 'local': sorted(local), 'other': sorted(unresolved)}
    return {'name': directory.name, 'file_types': dict(sorted(inventory.items())), 'references': refs}
