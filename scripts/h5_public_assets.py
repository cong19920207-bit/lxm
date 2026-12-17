"""Publish only the approved H5 images/fonts. Verify (never write) the existing star art."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re

if __package__:
    from .publish_daily_star_public_art import ILLUSTRATIONS
else:
    from publish_daily_star_public_art import ILLUSTRATIONS

ENDPOINT = 'oss-cn-hangzhou.aliyuncs.com'
BUCKETS = {'test': 'pj4-test', 'production': 'lxm-pj'}
ORIGINS = {'test': 'http://localhost:8000', 'production': 'https://cllxm.com'}
CACHE = 'public, max-age=31536000, immutable'
MIME = {'.webp': 'image/webp', '.jpg': 'image/jpeg', '.woff2': 'font/woff2'}
SCENE = 'images/home-scene/v4/'
AVATARS = 'images/home-thumbnails/v2/'
# No directory sync: exclude originals, exports, recordings, user uploads and unpublished art.
GROUPS = {
    'home/backgrounds': (SCENE, 'background background.dawn background.day background.noon '
                                 'background.pm background.sunset background.deep'),
    'home/characters': (SCENE, 'character'),
    'home/effects': (SCENE, 'hair_back_physics hair_front_physics hair_side_physics lamp_glow blink_crop'),
    'home/avatars': (AVATARS, 'default diary_1 loader_avatar emotion_calm emotion_curious emotion_happy '
                              'emotion_miss emotion_shy emotion_sleepy emotion_worry'),
}
FONTS = ('fonts/daily-star/wenkai-tc-400-common.woff2', 'fonts/ma-shan-zheng/latin-v18.woff2')


def inventory(files, env):
    base = f'https://{BUCKETS[env]}.{ENDPOINT}/'
    result = {}

    def add(path, key):
        data = files[path]
        result[path] = dict(url=base + key, sha256=sha256(data).hexdigest(), bytes=len(data),
                            mime=MIME[Path(path).suffix])

    for group, (directory, names) in GROUPS.items():
        for name in names.split():
            ext = '.jpg' if name == 'loader_avatar' else '.webp'
            prefix = directory + name + '.'
            paths = [p for p in files if p.startswith(prefix) and re.fullmatch(
                r'[a-f0-9]{12}' + re.escape(ext), p[len(prefix):])]
            if len(paths) != 1:
                raise ValueError(f'expected exactly one approved file: {prefix}*{ext}')
            path = paths[0]
            if path != prefix + sha256(files[path]).hexdigest()[:12] + ext:
                raise ValueError(f'content hash mismatch: {path}')
            add(path, f'h5/{group}/{Path(path).name}')
    for path in FONTS:
        add(path, f'h5/fonts/{Path(path).stem}.{sha256(files[path]).hexdigest()[:20]}.woff2')
    for name in ILLUSTRATIONS:
        ext = '.jpg' if name == 'nebula' else '.webp'
        path = f'images/daily-star/public/{name}{ext}'
        add(path, f'daily-star/h5/public/{name}.{sha256(files[path]).hexdigest()[:20]}{ext}')
    return result


def rewrite(text, assets, env):
    # Replace whole static literals only. Relative fallback directories still get the build ID.
    def replace(match):
        key = match.group(2)
        return match.group(1) + assets[key]['url'] if key in assets else match[0]

    def font(match):
        key = match.group(1)
        return f'url("{assets[key]["url"]}") format("woff2"), {match[0]}' if key in assets else match[0]

    text = re.sub(r'''(["'])/static/(images/[\w./-]+)(?=["'])''', replace, text)
    text = re.sub(r'''url\(["']/static/(fonts/[\w./-]+)["']\) format\(["']woff2["']\)''', font, text)
    if any(f'{bucket}.{ENDPOINT}' in text for other, bucket in BUCKETS.items() if other != env):
        raise ValueError('foreign OSS environment in build')
    return text


def publisher(env, config):
    import oss2
    bucket = BUCKETS[env]
    if (config.get('OSS_BUCKET') != bucket or
            config.get('OSS_ENDPOINT', '').removeprefix('https://').rstrip('/') != ENDPOINT or
            config.get('OSS_CDN_DOMAIN', '').removeprefix('https://').rstrip('/') != f'{bucket}.{ENDPOINT}'):
        raise ValueError('OSS configuration does not match target environment')
    auth = oss2.Auth(config['OSS_ACCESS_KEY_ID'], config['OSS_ACCESS_KEY_SECRET'])
    return oss2.Bucket(auth, 'https://' + ENDPOINT, bucket, connect_timeout=15)


def verify(assets, env, bucket=None, files=None):
    import httpx

    def check(path):
        item = assets[path]
        url = item['url']
        key = url.removeprefix(f'https://{BUCKETS[env]}.{ENDPOINT}/')
        if key == url or not key.startswith(('h5/', 'daily-star/h5/public/')):
            raise ValueError(f'invalid public target: {path}')
        status = 'verified'
        if bucket and key.startswith('h5/'):
            import oss2
            try:
                bucket.put_object(key, files[path], headers={
                    'x-oss-forbid-overwrite': 'true', 'x-oss-object-acl': 'public-read',
                    'Content-Type': item['mime'], 'Cache-Control': CACHE,
                })
                status = 'created'
            except oss2.exceptions.ServerError as exc:
                if exc.status != 409:
                    raise
                status = 'existing'
        response = client.get(url)
        headers = response.headers
        cache = {value.strip() for value in headers.get('cache-control', '').split(',')}
        if (response.status_code != 200 or sha256(response.content).hexdigest() != item['sha256']
                or headers.get('content-type', '').split(';')[0] != item['mime']
                or not {'public', 'max-age=31536000', 'immutable'}.issubset(cache)):
            raise ValueError(f'public HTTP {response.status_code}, digest/MIME/cache check failed: {path}')
        cors = headers.get('access-control-allow-origin')
        if path in FONTS and cors not in ('*', ORIGINS[env]):
            raise ValueError(f'font CORS check failed: {path}')
        return path, dict(**item, status=status, cors=cors, cache=headers.get('cache-control'))

    with httpx.Client(timeout=25, trust_env=False, headers={'Origin': ORIGINS[env]}) as client:
        with ThreadPoolExecutor(max_workers=4) as pool:
            return dict(pool.map(check, assets))


def source_files(root):
    files = {}
    for directory in (SCENE, AVATARS, 'images/daily-star/public'):
        for path in (root / directory).rglob('*'):
            if path.suffix in MIME:
                files[path.relative_to(root).as_posix()] = path
    files.update({key: root / key for key in FONTS})
    if any(path.resolve() != path.absolute() or not path.is_file() for path in files.values()):
        raise ValueError('public assets must be regular files')
    return {key: path.read_bytes() for key, path in files.items()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asset-env', required=True, choices=BUCKETS)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--publish', action='store_true', help='add missing home assets only, then verify all')
    action.add_argument('--verify', action='store_true', help='anonymous read only')
    args = parser.parse_args()
    try:
        files = source_files(Path('frontend/static'))
        assets = inventory(files, args.asset_env)
        bucket = None
        if args.publish:
            from dotenv import dotenv_values
            bucket = publisher(args.asset_env, {**dotenv_values('.env', interpolate=False), **os.environ})
        if args.publish or args.verify:
            assets = verify(assets, args.asset_env, bucket, files)
        print(json.dumps(assets, ensure_ascii=False, indent=2))
    except ValueError as exc:
        parser.exit(1, f'Asset check rejected: {exc}\n')
    except Exception as exc:
        # SDK errors may include request credentials. Never log the request or exception body.
        parser.exit(1, f'Asset operation failed: {type(exc).__name__} HTTP {getattr(exc, "status", "-")}\n')
