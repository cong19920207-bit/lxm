"""STEP-002: complete dependencies, deterministic immutability, failed builds stay inactive."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('appshell_build', ROOT / 'scripts/build_appshell.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='lxm-appshell-build-')
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name) / 'frontend'
        self.output = Path(self.temp.name) / 'builds'
        keys = [p.relative_to(ROOT / 'frontend/static').as_posix() for p in (ROOT / 'frontend/static/js/app').glob('*.js')]
        for key in keys + ['js/visitor-client.js', 'js/voice-microphone-worklet.js', 'js/voice-audio-transport.js']:
            self.write(key, (ROOT / 'frontend/static' / key).read_text())
        (self.source / 'app.html').write_text((ROOT / 'frontend/app.html').read_text())
        self.write('js/feature.js', "export const asset='/static/images/pixel.svg'; import('./lazy.js');")
        self.write('js/lazy.js', "export const value=1;")
        self.write('images/pixel.svg', '<svg xmlns="http://www.w3.org/2000/svg"/>')
        for asset in ['images/home-thumbnails/v2/loader_avatar.68494af2b4bf.jpg',
                      'images/Index/Index.png',
                      'images/home-scene/v4/character.2816096f87aa.webp',
                      'images/home-scene/v4/lamp_glow.a1425ca6fb0a.webp',
                      'images/home-scene/v4/blink_crop.33f4a94e6931.webp',
                      *['images/home-scene/v4/' + p.name for p in
                        (ROOT / 'frontend/static/images/home-scene/v4').glob('background.*.webp')]]:
            target = self.source / 'static' / asset
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((ROOT / 'frontend/static' / asset).read_bytes())
        self.write('css/page.css', '.page {background:url(../images/pixel.svg)}')
        p = self.source / 'templates/page.html'; p.parent.mkdir(); p.write_text('<img src="/static/images/pixel.svg">')

    def write(self, key, value):
        p = self.source / 'static' / key; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(value)

    def test_complete_versioned_closure_and_deterministic_rebuild(self):
        config = builder.build(self.source, self.output)
        self.assertEqual(config, builder.build(self.source, self.output))
        directory = self.output / config['buildId']
        manifest = json.loads((directory / 'manifest.json').read_text())
        self.assertEqual(manifest['resources']['js/feature.js']['dependencies'], ['images/pixel.svg', 'js/lazy.js'])
        self.assertEqual(manifest['resources']['css/page.css']['dependencies'], ['images/pixel.svg'])
        self.assertEqual(manifest['resources']['js/app/entry-performance.js']['dependencies'], sorted([
            'js/app/home-daylight.js',
            'images/home-scene/v4/character.2816096f87aa.webp',
            'images/home-scene/v4/lamp_glow.a1425ca6fb0a.webp',
            'images/home-scene/v4/blink_crop.33f4a94e6931.webp',
        ]))
        backgrounds = manifest['resources']['js/app/home-daylight.js']['dependencies']
        self.assertIn('images/Index/Index.png', backgrounds)
        self.assertEqual(sum(key.startswith('images/home-scene/v4/background.') for key in backgrounds), 7)
        self.assertIn(config['baseURL'] + 'images/pixel.svg', (directory / 'templates/page.html').read_text())
        for key, item in manifest['resources'].items():
            self.assertEqual(builder.digest((directory / key).read_bytes()), item['sha256'])
        self.assertIn('/static/app-builds/${config.buildId}/', (directory / 'js/app/entry.js').read_text())

    def test_pet_font_is_a_font_even_without_system_ttf_mapping(self):
        key = 'fonts/pet/dm-sans-600.ttf'
        font = self.source / 'static' / key
        font.parent.mkdir(parents=True)
        font.write_bytes((ROOT / 'frontend/static' / key).read_bytes())
        self.write('css/pages/pet.css', '@font-face{src:url("/static/fonts/pet/dm-sans-600.ttf")}')
        with patch.object(builder.mimetypes, 'guess_type', return_value=(None, None)):
            config = builder.build(self.source, self.output)
        manifest = json.loads((self.output / config['buildId'] / 'manifest.json').read_text())
        self.assertIn(key, manifest['resources']['css/pages/pet.css']['dependencies'])
        self.assertEqual(manifest['resources'][key]['mime'], 'font/ttf')

    def test_new_build_keeps_old_lazy_dependencies(self):
        first = builder.build(self.source, self.output)
        self.write('js/lazy.js', 'export const value=2;')
        second = builder.build(self.source, self.output)
        self.assertNotEqual(first['buildId'], second['buildId'])
        self.assertIn('value=1', (self.output / first['buildId'] / 'js/lazy.js').read_text())
        self.assertIn('value=2', (self.output / second['buildId'] / 'js/lazy.js').read_text())

    def test_missing_transitive_module_fails_without_publication(self):
        self.write('js/lazy.js', "export { value } from './missing.js';")
        with self.assertRaisesRegex(ValueError, 'missing static dependency'):
            builder.build(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_missing_css_image_fails(self):
        self.write('css/page.css', 'div{background:url(../images/missing.png)}')
        with self.assertRaisesRegex(ValueError, 'missing static dependency'):
            builder.build(self.source, self.output)

    def test_missing_worklet_fails(self):
        (self.source / 'static/js/voice-microphone-worklet.js').unlink()
        with self.assertRaisesRegex(ValueError, 'missing required resource'):
            builder.build(self.source, self.output)

    def test_immutable_directory_cannot_be_overwritten(self):
        config = builder.build(self.source, self.output)
        (self.output / config['buildId'] / 'js/lazy.js').write_text('corrupt')
        with self.assertRaisesRegex(ValueError, 'immutable build'):
            builder.build(self.source, self.output)


if __name__ == '__main__':
    unittest.main()
