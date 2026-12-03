const assert = require('node:assert/strict');
const { setup } = require('./appshell_browser_helpers.cjs');
const token = n => 'e30.' + Buffer.from(JSON.stringify({ user_id: n })).toString('base64url') + '.fixture';
(async () => {
  const s = await setup();
  try {
    await s.page.goto(s.origin + '/pages/chat.html'); await s.page.waitForFunction(() => document.getElementById('app-root').dataset.build);
    await s.page.evaluate(async base => {
      const { PageScope } = await import(base + 'js/app/page-context.js');
      window.makeOwner = name => {
        const old = AppShell.router.current; if (old) old.context.scope.dispose('fixture-route');
        const scope = new PageScope(); const root = document.createElement('section'); document.getElementById('app-root').replaceChildren(root);
        root.innerHTML = '<button id="open-login">登录</button>';
        AppShell.router.current = { route: { name }, root, context: { scope, routeEpoch: (old?.context.routeEpoch || 0) + 1, cleanup: (fn, opts) => scope.own(fn, opts) } };
      };
      makeOwner('chat'); window.posts = []; window.responseResolvers = []; window.restores = 0; window.legacyCallbacks = 0;
      AppShell.services.auth.onChange = () => { restores++; };
      AppShell.services.auth.clearPrivate = () => {};
      AppShell.services.auth.fetcher = async (url, options) => {
        posts.push({ url, method: options.method }); return new Promise(resolve => responseResolvers.push(resolve));
      };
    }, s.config.baseURL);
    const fill = async panel => {
      await s.page.locator('#auth-modal-' + panel + '-username').fill('abcdef');
      await s.page.locator('#auth-modal-' + panel + '-password').fill('abc12345');
      if (panel !== 'login') await s.page.locator('#auth-modal-' + panel + '-password2').fill('abc12345');
    };
    await s.page.evaluate(() => { document.getElementById('open-login').focus(); openLoginModal({ onSuccess: () => legacyCallbacks++ }); });
    await fill('login'); await s.page.locator('[data-auth-modal-submit="login"]').click();
    await s.page.locator('.auth-modal-close').click();
    assert.equal(await s.page.locator('#auth-modal-login-password').inputValue(), '');
    assert.equal(await s.page.evaluate(() => document.activeElement.id), 'open-login');
    await s.page.evaluate(() => {
      makeOwner('feed');
      window.acceptedCallbacks = 0;
      openLoginModal({onSuccess: () => acceptedCallbacks++});
    });
    await s.page.locator('#auth-modal-login-password').fill('new12345');
    await s.page.evaluate(value => responseResolvers.shift()(new Response(JSON.stringify({ code: 0, data: { token: value } }))), token(1));
    await s.page.waitForTimeout(30);
    assert.equal(await s.page.evaluate(() => AppShell.services.auth.snapshot().authenticated), false);
    assert.equal(await s.page.locator('#auth-modal-login-password').inputValue(), 'new12345');
    await s.page.locator('[data-auth-modal-switch="register"]').click(); await fill('register');
    await s.page.locator('[data-auth-modal-submit="register"]').click();
    await s.page.evaluate(value => responseResolvers.shift()(new Response(JSON.stringify({ code: 0, data: { token: value } }))), token(1));
    await s.page.waitForFunction(() => AppShell.services.auth.snapshot().principalId === '1');
    assert.equal(await s.page.locator('#auth-login-modal.is-open').count(), 0);
    assert.equal(await s.page.locator('#auth-modal-register-password').inputValue(), '');
    assert.deepEqual(await s.page.evaluate(() => ({ restores, legacyCallbacks, posts: posts.length })), { restores: 1, legacyCallbacks: 0, posts: 2 });
    assert.equal(await s.page.evaluate(() => acceptedCallbacks), 1, 'the successful modal owns exactly one callback');
    await s.page.evaluate(() => { window.confirmResult = null; showConfirm('退出登录','确认退出').then(value => confirmResult = value); makeOwner('diary'); });
    await s.page.waitForFunction(() => confirmResult === false);
    assert.equal(await s.page.locator('.modal-overlay').count(), 0);
    // Logout's first await: identity changes while its bound confirmation is visible.
    await s.page.evaluate(() => { window.logoutResult = null; AppShell.services.ui.logout().then(value => logoutResult = value); });
    await s.page.evaluate(value => AppShell.services.auth.accept(value), token(2));
    await s.page.waitForFunction(() => logoutResult === false);
    assert.equal(await s.page.evaluate(() => posts.filter(x => x.url.endsWith('/logout')).length), 0);
    // Logout's second await: explicit confirmation happened, but its HTTP response belongs to A.
    await s.page.evaluate(() => { window.logoutResult = null; AppShell.services.ui.logout().then(value => logoutResult = value); });
    await s.page.locator('.modal-confirm').click(); await s.page.waitForFunction(() => responseResolvers.length === 1);
    await s.page.evaluate(value => { AppShell.services.auth.accept(value); responseResolvers.shift()(new Response(JSON.stringify({ code: 0 }))); }, token(3));
    await s.page.waitForFunction(() => logoutResult === false);
    assert.equal(await s.page.evaluate(() => AppShell.services.auth.snapshot().principalId), '3');
    assert.deepEqual(s.errors, []);
    const report = await s.page.evaluate(() => ({ posts, principal: AppShell.services.auth.snapshot().principalId, legacyCallbacks, modalCount: document.querySelectorAll('#auth-login-modal').length }));
    if (process.env.APPSHELL_EVIDENCE_DIR) {
      const fs = require('node:fs'), path = require('node:path'); fs.mkdirSync(process.env.APPSHELL_EVIDENCE_DIR, { recursive: true });
      fs.writeFileSync(path.join(process.env.APPSHELL_EVIDENCE_DIR, 'auth-ui-browser.json'), JSON.stringify({ layer: 'Actual shared modal/Chrome submit/DOM; controlled auth responses and page owner', build: s.config.buildId, report, pass: true }, null, 2) + '\n');
    }
    console.log('PASS modal owner/attempt/sensitive cleanup, one restoration, confirmation cancel and both logout awaits');
  } finally { await s.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
