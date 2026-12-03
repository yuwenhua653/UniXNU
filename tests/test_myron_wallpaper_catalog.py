import plistlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'myron-runtime'))
from wallpaper_catalog import verify_default_wallpaper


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

    def test_asset_report_distinguishes_selected_files_from_unused_images(self):
        images = self.background.parent / 'assets'
        images.mkdir()
        (images/'item.heic').touch()
        (images/'spare.png').touch()
        self.background.write_text('<caml><source src="/assets/item.heic"/><source src="other.png"/></caml>')
        actual = verify_default_wallpaper(self.root, 'iPhone11,8', inspect_layers=True)
        report = actual['layers']['backgroundAnimationFileName']
        self.assertEqual(report['file_types']['.png'], 1)
        self.assertEqual(report['references']['main.caml'],
                         {'xml': True, 'local': ['assets/item.heic'], 'other': ['other.png']})

    def test_missing_layer(self):
        self.floating.unlink()
        with self.assertRaisesRegex(ValueError, 'floatingAnimationFileNameKey'):
            verify_default_wallpaper(self.root, 'iPhone11,8')


if __name__ == '__main__':
    unittest.main()
