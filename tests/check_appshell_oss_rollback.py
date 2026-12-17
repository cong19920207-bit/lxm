"""Local Docker drill for two immutable TEST builds.

Use only an isolated copy of the two builds and ephemeral containers. Real
activation checks contact the test bucket anonymously. Neither the active
mount nor either daily service is a stop/start target.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_appshell import release, validate  # noqa: E402


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, timeout=60).strip()


def service_info(name):
    image, started = docker('inspect', '--format', '{{.Image}} {{.State.StartedAt}}', name).split()
    return dict(image=image, started=started)


def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def drill(previous, candidate):
    source = ROOT / 'frontend'
    check(previous != candidate, 'two distinct builds required')
    versions = {}
    for build in [previous, candidate]:
        descriptor, _ = validate(source, build)
        check(descriptor.get('assetEnv') == 'test', 'test builds only')
        versions[build] = descriptor
    active = sha((source / 'app-entry.html').read_bytes())
    daily = {'fastapi': 'lxm_backend', 'nginx': 'lxm_nginx'}
    before = {kind: service_info(name) for kind, name in daily.items()}
    evidence = dict(images=before, previous=previous, candidate=candidate, actions=[], checks=[])
    with tempfile.TemporaryDirectory(prefix='h5-oss-rollback-') as tmp, httpx.Client(
            timeout=4, trust_env=False, follow_redirects=False) as client:
        root = Path(tmp).resolve() / 'frontend'
        for build in versions:
            folder = Path('static/app-builds') / build
            shutil.copytree(source / folder, root / folder)
        # Bootstrap the private copy to the prior known-good entry.
        shutil.copyfile(root / versions[previous]['baseURL'].lstrip('/') / 'app.html', root / 'app-entry.html')
        ids, urls = {}, {}

        def activate(old, new):
            result = release(root, 'activate', new, versions[old]['shellSHA256'], 'test')
            check(result['current'] == versions[new]['shellSHA256'], 'activation did not select target')
            check(sha(Path(result['backup']).read_bytes()) == versions[old]['shellSHA256'], 'backup mismatch')
            evidence['actions'].append(dict(previous=old, current=new, backupVerified=True))

        def online(kind, expected, stage):
            origin = urls[kind]
            for attempt in range(60):
                try:
                    response = client.get(origin + '/pages/index.html')
                    if response.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(.25)
            else:
                raise RuntimeError(f'{kind} not ready during {stage}')
            digest = sha(response.content)
            check(digest == versions[expected]['shellSHA256'], f'{kind} entry mismatch: {stage}')
            check('no-cache' in response.headers.get('cache-control', ''), 'stale entry cache')
            for desc in versions.values():
                manifest = client.get(origin + desc['manifestURL'])
                check(manifest.status_code == 200 and sha(manifest.content) == desc['manifestSHA256'], 'manifest mismatch')
                for name in ['js/app/home-daylight.js', 'images/home-scene/v4/background.noon.6440388f04db.webp']:
                    item = manifest.json()['resources'][name]
                    response = client.get(origin + item['url'])
                    check(response.status_code == 200 and sha(response.content) == item['sha256'], 'resident file mismatch')
                    check('immutable' in response.headers.get('cache-control', ''), 'missing immutable caching')
            evidence['checks'].append(dict(stage=stage, service=kind, entry=expected, sha256=digest, bothVersions=True))

        def both(expected, stage):
            for kind in daily:
                online(kind, expected, stage)
            print(stage, expected, flush=True)

        try:
            for kind, target, mount in [('fastapi',8000,'/app/frontend'), ('nginx',80,'/usr/share/nginx/html')]:
                local = port()
                urls[kind] = f'http://127.0.0.1:{local}'
                args = ['run','-d','--pull=never','--label','lxm.test=home-oss-rollback',
                        '-p',f'127.0.0.1:{local}:{target}', '-v', f'{root}:{mount}:ro']
                image = before[kind]['image']
                if kind == 'fastapi':
                    args += ['--tmpfs','/app/logs','--entrypoint','python',image,'-B','-m','uvicorn',
                             'backend.main:app','--host','0.0.0.0','--port','8000','--lifespan','off',
                             '--timeout-graceful-shutdown','1','--no-access-log']
                else:
                    args += ['-v',str(ROOT / 'nginx/nginx.conf') + ':/etc/nginx/nginx.conf:ro',image]
                ids[kind] = docker(*args)
            both(previous, 'baseline')
            for failed, survivor in [('nginx','fastapi'), ('fastapi','nginx')]:
                activate(previous, candidate)
                both(candidate, 'before-' + failed + '-failure')
                docker('stop','--time','3',ids[failed])
                try:
                    probe = client.get(urls[failed] + '/pages/index.html')
                except httpx.TransportError:
                    evidence['checks'].append(dict(stage='offline', service=failed, unreachable=True))
                else:
                    raise RuntimeError(f'{failed} unexpectedly answered HTTP {probe.status_code}')
                online(survivor, candidate, failed + '-offline')
                activate(candidate, previous)
                online(survivor, previous, failed + '-offline-rollback')
                docker('start',ids[failed])
                both(previous, 'restored-after-' + failed)
        finally:
            for container in ids.values():
                docker('rm','-f',container)
    check(before == {k:service_info(v) for k,v in daily.items()}, 'daily service changed during test')
    check(active == sha((source / 'app-entry.html').read_bytes()), 'daily entry changed during test')
    evidence.update(status='PASS', dailyEntryUnchanged=active, dailyStartsUnchanged=True)
    return evidence


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('previous')
    parser.add_argument('candidate')
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    result = drill(args.previous, args.candidate)
    args.report.write_text(json.dumps(result, indent=2) + '\n')
    print('PASS both HTTP failure/rollback directions')
