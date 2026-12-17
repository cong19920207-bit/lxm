"""Build/activation tests use local fixtures only, with no OSS credentials or network."""
import hashlib
import json
from pathlib import Path

import pytest

from scripts import build_appshell, h5_public_assets as public, release_appshell

FRONTEND = Path(__file__).resolve().parents[1] / 'frontend'


def test_approved_assets_only_and_content_addresses():
    files = public.source_files(FRONTEND / 'static')
    excluded = {'images/home-scene/v4/original.png', 'images/home-thumbnails/v2/private.123456789abc.webp'}
    files.update(dict.fromkeys(excluded, b'unapproved'))
    assets = public.inventory(files, 'test')
    assert excluded.isdisjoint(assets)
    assert len(assets) == 48
    assert [sum('/h5/' + group + '/' in v['url'] for v in assets.values())
            for group in ['home/backgrounds', 'home/characters', 'home/effects', 'home/avatars', 'fonts']] == [7, 1, 5, 10, 2]
    assert sum('/daily-star/h5/public/' in v['url'] for v in assets.values()) == 23
    for key, value in assets.items():
        digest = hashlib.sha256(files[key]).hexdigest()
        assert digest == value['sha256'] and digest[:12] in value['url']
        assert value['url'].startswith('https://pj4-test.oss-cn-hangzhou.aliyuncs.com/')
    files['images/home-scene/v4/background.c094490a4d8e.webp'] = b'changed'
    with pytest.raises(ValueError, match='hash mismatch'):
        public.inventory(files, 'test')


def test_publish_rejects_wrong_environment_before_authentication():
    with pytest.raises(ValueError, match='target environment'):
        public.publisher('test', {'OSS_BUCKET':'lxm-pj'})


def test_environment_builds_and_activation_guards(tmp_path, monkeypatch):
    output = tmp_path / 'static/app-builds'
    builds = {}
    for env, bucket, other in [('production', 'lxm-pj', 'pj4-test'), ('test', 'pj4-test', 'lxm-pj')]:
        result = build_appshell.build(FRONTEND, output, env)
        builds[env] = result['buildId']
        directory = output / result['buildId']
        descriptor, _ = release_appshell.validate(tmp_path, result['buildId'])
        assert descriptor['assetEnv'] == env
        text = '\n'.join(p.read_text() for p in directory.rglob('*') if p.suffix in {'.css', '.js', '.html'})
        assert other + '.oss-' not in text
        domain = 'https://' + bucket + '.oss-cn-hangzhou.aliyuncs.com/'
        assert (directory / 'js/app/home-daylight.js').read_text().count(domain + 'h5/home/backgrounds/') == 7
        assert (directory / 'js/daily-star/public-art.js').read_text().count(domain + 'daily-star/h5/public/') == 23
        css = (directory / 'css/home-window.css').read_text()
        assert css.count(domain + 'h5/fonts/') == 2
        assert css.count(result['baseURL'] + 'fonts/') == 2
        assert (directory / 'css/pages/xingyu.css').read_text().count(domain + 'h5/fonts/') == 1
        manifest = json.loads((directory / 'manifest.json').read_text())
        assert all(art['url'] in text for key, art in manifest['publicAssets'].items() if '/diary_1.' not in key)
    assert builds['test'] != builds['production']
    assert build_appshell.build(FRONTEND, output, 'test')['buildId'] == builds['test']
    with pytest.raises(ValueError, match='differs from build'):
        release_appshell.release(tmp_path, 'activate', builds['test'], 'absent', 'production')

    def unavailable(assets, env):
        assert len(assets) == 48 and env == 'test'
        raise ValueError('public verification failed')

    monkeypatch.setattr(public, 'verify', unavailable)
    with pytest.raises(ValueError, match='verification failed'):
        release_appshell.release(tmp_path, 'activate', builds['test'], 'absent', 'test')
    assert not (tmp_path / 'app-entry.html').exists()
