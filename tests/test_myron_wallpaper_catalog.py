import plistlib
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'myron-runtime'))
from wallpaper_catalog import decoded_png_shape, verify_default_wallpaper


class DonorWallpaperTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        root = self.root / 'Library/Wallpaper'
        collection = root / 'Collections/iOS_17.wallpaperCollection'
        wallpaper = collection / 'Wallpapers/7565.wallpaper'
        self.background = wallpaper / 'background.ca/main.caml'
        self.floating = wallpaper / 'floating.ca/main.caml'
        for layer in (self.background, self.floating):
            layer.parent.mkdir(parents=True)
            layer.write_text('<caml/>')
        reference = {'collectionIdentifier': 'common', 'wallpaperIdentifier': 7565}
        missing = {'collectionIdentifier': 'pro', 'wallpaperIdentifier': 7600}
        for path, data in (
                (root / 'DefaultWallpapers~iphone.plist',
                 {'default': reference, 'iPhone15,2': {'default': missing}}),
                (collection / 'WallpaperCollection.plist',
                 {'identifier': 'common', 'order': [7565]}),
                (wallpaper / 'Wallpaper.plist', {
                    'identifier': 7565, 'logicalScreenClass': '414w-896h@2x~iphone',
                    'assets': {'lockAndHome': {'default': {
                        'backgroundAnimationFileName': 'background.ca',
                        'floatingAnimationFileNameKey': 'floating.ca'}}}})):
            path.write_bytes(plistlib.dumps(data))

    def test_board_fallback_and_absent_pro_default(self):
        actual = verify_default_wallpaper(self.root, 'iPhone11,8')
        self.assertEqual((actual['collection_id'], actual['wallpaper_id']), ('common', 7565))
        with self.assertRaisesRegex(ValueError, 'pro/7600'):
            verify_default_wallpaper(self.root, 'iPhone15,2')

    def test_missing_phone_catalog_is_distinct_from_present_collection_manifest(self):
        directory = self.root / 'Library/Wallpaper/Collections'
        (directory / 'Collections~ipad.plist').write_bytes(plistlib.dumps({'order': ['common']}))
        report = verify_default_wallpaper(self.root, 'iPhone11,8')['catalog']
        self.assertEqual(report['defaults'], 'DefaultWallpapers~iphone.plist')
        for kind in ('collections', 'wallpapers'):
            self.assertIsNone(report[kind]['candidate'])
            self.assertEqual([entry['status'] for entry in report[kind]['files'].values()],
                             ['missing', 'missing'])

    def test_generic_fallback_and_top_level_order(self):
        directory = self.root / 'Library/Wallpaper'
        (directory / 'DefaultWallpapers~iphone.plist').rename(directory / 'DefaultWallpapers.plist')
        (directory / 'Wallpapers.plist').write_bytes(plistlib.dumps([{'wallpaperType': 'Dynamic'}]))
        (directory / 'Collections/Collections.plist').write_bytes(
            plistlib.dumps({'order': ['other', 'common']}, fmt=plistlib.FMT_BINARY))
        report = verify_default_wallpaper(self.root, 'iPhone11,8')['catalog']
        self.assertEqual(report['defaults'], 'DefaultWallpapers.plist')
        self.assertEqual(report['wallpapers']['candidate'], 'Wallpapers.plist')
        indexes = report['collections']
        self.assertEqual(indexes['candidate'], 'Collections.plist')
        self.assertEqual(indexes['files']['Collections.plist'],
                         {'status': 'parsed', 'order_count': 2, 'order_has_default': True})
        (directory / 'Collections/Collections~iphone.plist').write_bytes(plistlib.dumps({'order': ['other']}))
        indexes = verify_default_wallpaper(self.root, 'iPhone11,8')['catalog']['collections']
        self.assertEqual(indexes['candidate'], 'Collections~iphone.plist')
        self.assertFalse(indexes['files']['Collections~iphone.plist']['order_has_default'])
        self.assertTrue(indexes['files']['Collections.plist']['order_has_default'])

    def test_bad_indexes_do_not_mask_asset_checks_or_imply_generic_fallback(self):
        directory = self.root / 'Library/Wallpaper'
        (directory / 'Collections/Collections~iphone.plist').write_bytes(b'<?xml version="1.0"?><plist>')
        (directory / 'Collections/Collections.plist').write_bytes(plistlib.dumps({'order': 'common'}))
        indexes = verify_default_wallpaper(self.root, 'iPhone11,8')['catalog']['collections']
        self.assertEqual(indexes['candidate'], 'Collections~iphone.plist')
        self.assertEqual(indexes['files']['Collections~iphone.plist'], {'status': 'invalid_plist'})
        self.assertEqual(indexes['files']['Collections.plist'], {'status': 'unrecognized_order'})
        self.floating.unlink()
        with self.assertRaisesRegex(ValueError, 'floatingAnimationFileNameKey'):
            verify_default_wallpaper(self.root, 'iPhone11,8')

    def test_asset_report_distinguishes_selected_files_from_unused_images(self):
        images = self.background.parent / 'assets'
        images.mkdir()
        (images/'item light.heic').touch()
        (images/'spare.png').touch()
        self.background.write_text('<caml><source src="/assets/item%20light.heic"/><source src="other.png"/></caml>')
        actual = verify_default_wallpaper(self.root, 'iPhone11,8', inspect_layers=True)
        report = actual['layers']['backgroundAnimationFileName']
        self.assertEqual(report['file_types']['.png'], 1)
        self.assertEqual(report['references']['main.caml'],
                         {'xml': True, 'local': ['assets/item light.heic'], 'other': ['other.png'], 'missing_relative': []})

    def test_artwork_geometry_and_actual_referenced_layers(self):
        good = {'artwork-scale-factor': 2, 'artwork-device-subtype': 1792}
        wrong = {'artwork-scale-factor': 3, 'artwork-device-subtype': 2556}
        for main in (self.background, self.floating):
            (main.parent/'assets').mkdir()
            (main.parent/'assets/day one.heic').touch()
            main.write_text('<caml><source src="assets/day%20one.heic"/></caml>')
        verify_default_wallpaper(self.root, 'iPhone11,8', artwork=good, inspect_layers=True)
        with self.assertRaisesRegex(ValueError, 'artwork'):
            verify_default_wallpaper(self.root, 'iPhone11,8', artwork=wrong)
        (self.background.parent/'assets/day one.heic').unlink()
        with self.assertRaisesRegex(ValueError, 'Unresolved images'):
            verify_default_wallpaper(self.root, 'iPhone11,8', artwork=good, inspect_layers=True)

    def test_missing_layer(self):
        self.floating.unlink()
        with self.assertRaisesRegex(ValueError, 'floatingAnimationFileNameKey'):
            verify_default_wallpaper(self.root, 'iPhone11,8')

    def test_decode_verifies_pixels_for_each_selected_file(self):
        def chunk(kind, value):
            return struct.pack('>I', len(value)) + kind + value + struct.pack('>I', zlib.crc32(kind + value))
        png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 2, 1, 8, 6, 0, 0, 0))
               + chunk(b'IDAT', zlib.compress(bytes(9))) + chunk(b'IEND', b''))
        for main in (self.background, self.floating):
            (main.parent / 'assets').mkdir()
            (main.parent / 'assets/Day One.HEIC').touch()
            main.write_text('<caml src="assets/Day%20One.HEIC"/>')
        def export(args, **kwargs):
            self.assertEqual(Path(args[4]).name, 'Day One.HEIC')
            Path(args[-1]).write_bytes(png)
        with patch('wallpaper_catalog.subprocess.run', side_effect=export) as run:
            result = verify_default_wallpaper(self.root, 'iPhone11,8', decode_images=True)
        self.assertEqual(run.call_count, 2)
        for layer in result['layers'].values():
            self.assertEqual(layer['decoded_images'], {'assets/Day One.HEIC': {'width': 2, 'height': 1, 'color_type': 6}})
        output = self.root / 'bad.png'
        output.write_bytes(png[:-1])
        with self.assertRaises(ValueError):
            decoded_png_shape(output)
        output.write_bytes(png[:-16] + bytes([png[-16] ^ 1]) + png[-15:])
        with self.assertRaisesRegex(ValueError, 'checksum'):
            decoded_png_shape(output)


if __name__ == '__main__':
    unittest.main()
