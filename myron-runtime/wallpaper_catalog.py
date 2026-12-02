"""Check the default layered wallpaper on the read-only N104 OS volume."""
import plistlib
from pathlib import Path


def read_plist(path):
    with path.open('rb') as stream:
        return plistlib.load(stream)


def verify_default_wallpaper(os_root, fallback):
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
            for key in ('backgroundAnimationFileName', 'floatingAnimationFileNameKey'):
                name = layers[key]
                if not name or Path(name).name != name or not (manifest.parent / name / 'main.caml').is_file():
                    raise ValueError(f'Incomplete donor wallpaper {identifier}: {key}')
            return dict(fallback=fallback, collection_id=collection_id, wallpaper_id=identifier,
                        logical_screen_class=wallpaper['logicalScreenClass'])
    raise ValueError(f'Donor has no default wallpaper {collection_id}/{identifier} for {fallback}')
