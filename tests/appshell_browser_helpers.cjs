// Local, isolated full resource builds. API replies are CONTROLLED unless explicitly delegated.
const fs = require('node:fs'), path = require('node:path'), http = require('node:http'), os = require('node:os');
const { execFileSync } = require('node:child_process');
const { chromium } = require(process.env.HOME_PLAYWRIGHT_PATH || 'playwright');

async function setup({ sourceRoot = 'frontend', api, fault, nativeBfcache = false, minimalRoutes = true, hasTouch = false } = {}) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'lxm-appshell-browser-'));
  // Mechanism tests install their own route fixtures. Real-page tests explicitly
  // use minimalRoutes:false; do not let newly migrated pages auto-start underneath a fixture.
  if (minimalRoutes) {
    const source = path.join(folder, 'source');
    fs.cpSync(sourceRoot, source, { recursive: true, filter: value => !value.endsWith(path.join('static', 'js', 'pages')) && !value.endsWith(path.join('static', 'app-builds')) });
    sourceRoot = source;
  }
  const config = JSON.parse(execFileSync('python3', ['scripts/build_appshell.py', '--source-root', sourceRoot, '--output-dir', folder], { encoding: 'utf8' }));
  const directory = path.join(folder, config.buildId);
  const manifest = JSON.parse(fs.readFileSync(path.join(directory, 'manifest.json')));
  const requests = [], errors = [];
  const server = http.createServer(async (request, response) => {
    const url = new URL(request.url, 'http://localhost'); requests.push({ path: url.pathname, method: request.method });
    if (api && url.pathname.startsWith('/api/')) return api(request, response, url);
    if (fault && await fault(request, response, url)) return;
    if (/^\/pages\/(index|chat|feed|diary|memory|relationship|settings|login|pet|xingyu)\.html$/.test(url.pathname)) {
      response.writeHead(200, { 'Content-Type': 'text/html', 'Cache-Control': 'no-cache' });
      response.end(fs.readFileSync(path.join(directory, 'app.html'))); return;
    }
    if (url.pathname.startsWith(config.baseURL)) {
      const key = decodeURIComponent(url.pathname.slice(config.baseURL.length));
      if (manifest.resources[key] || key === 'manifest.json') {
        response.writeHead(200, { 'Content-Type': manifest.resources[key]?.mime || 'application/json',
          'Cache-Control': 'public, max-age=31536000, immutable' });
        response.end(fs.readFileSync(path.join(directory, key))); return;
      }
    }
    response.writeHead(404).end();
  });
  let browser;
  const close = async () => { if (browser) await browser.close(); await new Promise(resolve => server.close(resolve)); fs.rmSync(folder, { recursive: true, force: true }); };
  try {
    await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve); });
    browser = await chromium.launch({ headless: true, executablePath: process.env.HOME_CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
      ...(nativeBfcache ? { ignoreDefaultArgs: ['--disable-back-forward-cache'] } : {}) });
    const context = await browser.newContext({ hasTouch, viewport: { width: 390, height: 844 } });
    const page = await context.newPage(); page.on('pageerror', error => errors.push(error.message));
    return { origin: `http://127.0.0.1:${server.address().port}`, config, manifest, directory, page, context, browser, requests, errors, close };
  } catch (error) { await close(); throw error; }
}
module.exports = { setup };
