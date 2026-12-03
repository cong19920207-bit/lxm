const assert = require('node:assert/strict');
const { setup } = require('./appshell_browser_helpers.cjs');

const wall = '2026-11-04T09:59:59';
const clock = '2026-11-04T02:00:01Z';
const token = 'e30.' + Buffer.from(JSON.stringify({user_id: 1})).toString('base64url') + '.fixture';
const photos = Array.from({length: 7}, (_, i) => '/feed-test-photo/' + i);
const brokenPhoto = '/feed-test-photo/broken';
const slowPhoto = '/feed-test-photo/slow';
const home = {home_city: '杭州', signature: '今天也要好好生活呀~'};
const portrait = '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="#8c6aa2"/></svg>';
const landscape = '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"><rect width="400" height="300" fill="#dcb6bc"/></svg>';
const post = (id, fields = {}) => ({
  id, content_text: '第 ' + id + ' 条动态', city: '青岛', scheduled_publish_time: wall,
  image_urls: [], display_likes: 0, display_comments: 0, user_liked: false, comments: [], ...fields,
});
const reply = {id: 201, content: '下次一起去走走。', lxm_reply: '好呀！', reply_to_lxm: false};
const long = ('出门买花，顺路去看了一眼海。今天风很大。'.repeat(14)) + '\n\n#散步# 走一走就好了。';
const mediaPosts = [
  post(1, {content_text: '今天风很大。'}),
  post(2, {image_urls: photos.slice(0, 1)}),
  post(3, {content_text: long}),
  post(4, {image_urls: photos.slice(0, 2), scheduled_publish_time: '2026-11-03T23:59:59'}),
  post(5, {image_urls: photos.slice(0, 3), city: '', scheduled_publish_time: '2026-11-03T23:59:59'}),
  post(6, {image_urls: photos.slice(0, 4), scheduled_publish_time: '2026-11-03T23:59:59'}),
  post(7, {image_urls: photos, scheduled_publish_time: '2026-11-02T14:30:00'}),
  post(8, {image_urls: [brokenPhoto], scheduled_publish_time: '2026-11-02T14:30:00'}),
];
const payload = (posts, next_cursor = null) => ({posts, next_cursor});

function respond(res, data, code = 0, message = '', status = 200) {
  res.writeHead(status, {'Content-Type': 'application/json'});
  res.end(JSON.stringify({code, data, message}));
}
function loseResponse(res) {
  res.writeHead(200, {'Content-Type': 'application/json', 'Content-Length': '999'});
  res.write('{"code":');
  setImmediate(() => res.destroy());
}
function deferred() {
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  return {pending, release};
}

(async () => {
  const passed = new Set();
  const mark = (...keys) => keys.forEach(key => {
    assert.ok(!passed.has(key), 'Duplicated case ' + key);
    passed.add(key);
  });
  let header = home, badge = 7, anchor = null, first = payload(mediaPosts), next = payload([]);
  let listGate, pageGate, imageGate, likeGate, commentGate, readFailure, pageFailure;
  let likeMode = 'success', commentMode = 'success', badgeExpired = false, commentId = 300;
  const events = [], writes = [];
  const s = await setup({
    minimalRoutes: false,
    async fault(req, res, url) {
      const path = url.pathname;
      if (!path.startsWith('/feed-test-photo/')) return false;
      if (path === brokenPhoto) { res.writeHead(404).end(); return true; }
      if (path === slowPhoto && imageGate) await imageGate.pending;
      res.writeHead(200, {'Content-Type': 'image/svg+xml'});
      res.end(path === photos[0] ? portrait : landscape);
      return true;
    },
    async api(req, res, url) {
      const path = url.pathname;
      const signedIn = Boolean(req.headers.authorization);
      if (path === '/api/feed/config/header') return respond(res, header);
      if (path === '/api/auth/login') return respond(res, {token});
      if (path === '/api/chat/unread') {
        if (badgeExpired) {
          badgeExpired = false;
          return respond(res, null, 401, '会话已失效', 401);
        }
        return respond(res, {count: badge});
      }
      if (path === '/api/feed/enter') {
        writes.push({path});
        return respond(res, {anchor_comment_id: anchor});
      }
      if (path === '/api/feed/events') {
        res.writeHead(200, {'Content-Type': 'text/event-stream'});
        res.write(': heartbeat\n\n');
        events.push(res);
        return;
      }
      if (path === '/api/feed/list') {
        const later = url.searchParams.has('cursor');
        const gate = later ? pageGate : listGate;
        if (gate) await gate.pending;
        if (later ? pageFailure : readFailure) return respond(res, null, 10500, later ? '下一页读取失败' : '当前列表读取失败');
        const data = structuredClone(later ? next : first);
        if (!signedIn) for (const row of data.posts) { delete row.user_liked; delete row.comments; }
        return respond(res, data);
      }
      if (path.endsWith('/like')) {
        writes.push({path, method: req.method});
        if (likeGate) await likeGate.pending;
        if (likeMode === 'expired') return respond(res, null, 401, '会话已失效', 401);
        if (likeMode === 'failure') return respond(res, null, 10500, '点赞失败');
        if (likeMode === 'unknown') return loseResponse(res);
        const row = first.posts.find(p => path === '/api/feed/' + p.id + '/like');
        row.user_liked = req.method === 'POST';
        row.display_likes += row.user_liked ? 1 : -1;
        return respond(res, {user_liked: row.user_liked, display_likes: row.display_likes});
      }
      if (path.endsWith('/comments')) {
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        const body = JSON.parse(Buffer.concat(chunks));
        writes.push({path, body});
        if (commentGate) await commentGate.pending;
        if (commentMode === 'rate') return respond(res, null, 10504);
        if (commentMode === 'failure') return respond(res, null, 10500, '评论发送失败');
        if (commentMode === 'unknown') return loseResponse(res);
        const row = first.posts.find(p => path === '/api/feed/' + p.id + '/comments');
        const id = ++commentId;
        row.comments.push({id, ...body});
        row.display_comments++;
        return respond(res, {comment_id: id});
      }
      return respond(res, {});
    },
  });
  const {page} = s;
  page.setDefaultTimeout(9000);
  const loc = selector => page.locator(selector);
  const item = id => loc('[data-post-id="' + id + '"]');
  const images = id => item(id).locator('.feed-images');
  const modal = loc('#auth-login-modal.is-open');
  const input = loc('#comment-input');
  const send = loc('#comment-send');
  const skeleton = loc('.skeleton-card');
  const boot = loc('#feed-boot-loading');
  const toast = text => loc('.toast-item').filter({hasText: text}).waitFor({state: 'visible'});
  const dates = () => loc('.feed-date-heading time').allTextContents();
  const endBoot = () => boot.waitFor({state: 'hidden'});
  const navigate = async (path = '/pages/feed.html') => {
    await page.goto(s.origin + path);
    await page.waitForFunction(() => window.AppShell?.router.current?.phase === 'mounted');
    if (await loc('#app-entry').count()) {
      await loc('#app-entry-direct').click();
      await loc('#app-entry').waitFor({state: 'detached'});
    }
  };
  const pull = async () => {
    await page.evaluate(() => {
      scrollTo(0, 0);
      for (const [type, y] of [['touchstart', 100], ['touchmove', 205]]) {
        window.dispatchEvent(new TouchEvent(type, {touches: [new Touch({identifier: 1, target: document.body, clientY: y})]}));
      }
    });
  };
  const pullEnd = () => page.evaluate(() => window.dispatchEvent(new TouchEvent('touchend')));
  const waitText = (selector, value) => page.waitForFunction(([q, text]) => document.querySelector(q)?.textContent === text, [selector, value]);
  const writeCount = suffix => writes.filter(write => write.path.endsWith(suffix)).length;
  const ready = id => item(id).waitFor();
  try {
    await page.clock.install({time: new Date(clock)});
    await page.addInitScript(() => {
      const native = window.IntersectionObserver;
      window.IntersectionObserver = class extends native {
        constructor(callback, options) {
          super(callback, options);
          if (!options?.threshold) window.feedObserveBottom = target => callback([{target, isIntersecting: true}]);
        }
        observe(target) {
          if (target.id !== 'bottom-sentinel') super.observe(target);
        }
      };
    });
    const paginate = () => page.evaluate(() => window.feedObserveBottom(document.querySelector('#bottom-sentinel')));
    listGate = deferred();
    await navigate();
    await boot.waitFor({state: 'visible'});
    assert.equal(await loc('.feed-item').count(), 0);
    mark('boot');
    listGate.release();
    listGate = null;
    await ready(8);
    await endBoot();
    assert.equal(await loc('.feed-item').count(), 8);
    assert.equal(await loc('#comment-panel').isHidden(), true);
    assert.equal(await loc('#feed-home-city').textContent(), '杭州');
    assert.equal(await loc('#feed-home-city').evaluate(node => getComputedStyle(node).backgroundColor), 'rgba(0, 0, 0, 0)');
    assert.equal(await loc('.feed-author-avatar').first().evaluate(img => img.naturalWidth > 0), true);
    assert.deepEqual(await dates(), ['11月4日', '11月3日', '11月2日']);
    assert.equal(await item(4).locator('.feed-time').textContent(), '昨天');
    assert.equal(await item(5).locator('.feed-city').count(), 0);
    assert.equal(await item(1).locator('.feed-images').count(), 0);
    assert.equal(await item(1).locator('.feed-expand').isHidden(), true);
    assert.equal(await item(3).locator('.feed-expand').textContent(), '展开全文');
    assert.equal(await item(3).locator('.feed-text.collapsed').count(), 1);
    mark('overview', 'date', 'short', 'folded');
    await item(3).locator('.feed-expand').click();
    assert.equal(await item(3).locator('.feed-text.collapsed').count(), 0);
    assert.equal(await item(3).locator('.feed-text').textContent(), long);
    assert.equal(await item(3).locator('.hashtag').textContent(), '#散步#');
    await item(3).locator('.feed-expand').click();
    assert.equal(await item(3).locator('.feed-text.collapsed').count(), 1);
    mark('expanded');
    for (const width of [320, 390]) {
      await page.setViewportSize({width, height: 844});
      const single = images(2).locator('img');
      await single.evaluate(img => img.decode());
      const frames = await Promise.all([single, images(4), images(6)].map(node => node.boundingBox()));
      assert.deepEqual(frames.map(({x, width}) => [x, width]), frames.map(() => [frames[0].x, frames[0].width]));
      assert.ok(Math.abs(frames[0].width / frames[0].height - 4 / 5) < 0.005);
      assert.equal(await images(2).locator('.thumb').evaluate(el => getComputedStyle(el).boxShadow), 'none');
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    }
    assert.equal(await images(4).locator('img').count(), 2);
    const pair = await images(4).locator('img').evaluateAll(imgs => imgs.map(img => img.getBoundingClientRect().toJSON()));
    assert.equal(pair[0].top, pair[1].top);
    assert.ok(pair[0].width < pair[1].left);
    for (const [id, count] of [[5, 3], [6, 4], [7, 7]]) {
      assert.equal(await images(id).locator('img').count(), count);
      assert.equal(await images(id).locator('.feed-album-count').textContent(), '1 / ' + count);
      assert.equal(await images(id).locator('button:not([data-idx])').count(), 0);
    }
    await images(8).scrollIntoViewIfNeeded();
    await images(8).locator('.img-failed').waitFor();
    mark('single', 'pair', 'three', 'four', 'many', 'broken');

    await images(2).locator('.thumb').click();
    assert.equal(await loc('.preview-counter').textContent(), '1 / 1');
    assert.equal(await loc('.preview-overlay img').getAttribute('src'), photos[0]);
    await loc('.preview-close').click();
    mark('viewerOne');
    const track = images(6).locator('.feed-album-track');
    await track.scrollIntoViewIfNeeded();
    await track.press('ArrowRight');
    await waitText('[data-post-id="6"] .feed-album-count', '2 / 4');
    await track.press('ArrowLeft');
    await waitText('[data-post-id="6"] .feed-album-count', '1 / 4');
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Emulation.setTouchEmulationEnabled', {enabled: true, maxTouchPoints: 2});
    const box = await track.boundingBox();
    const x = Math.round(box.x + box.width * 0.78), y = Math.round(box.y + box.height / 2);
    await cdp.send('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x, y}]});
    for (const distance of [35, 70, 105, 140, 175, 210]) {
      await cdp.send('Input.dispatchTouchEvent', {type: 'touchMove', touchPoints: [{x: x - distance, y}]});
    }
    await cdp.send('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
    await waitText('[data-post-id="6"] .feed-album-count', '2 / 4');
    await track.locator('[data-idx="1"]').click();
    assert.equal(await loc('.preview-counter').textContent(), '2 / 4');
    const currentSlide = '.preview-slide[aria-hidden="false"]';
    const touch = (type, touchPoints = []) => cdp.send('Input.dispatchTouchEvent', {type, touchPoints});
    const swipeStart = {x: 275, y: 400};
    const centered = () => page.waitForFunction(s => Math.abs(document.querySelector(s).getBoundingClientRect().left) < 1, currentSlide);
    await touch('touchStart', [swipeStart]);
    await touch('touchMove', [{x: 242, y: 400}]);
    const midDrag = await loc(currentSlide).evaluate(el => ({
      left: el.getBoundingClientRect().left, next: el.nextElementSibling.getBoundingClientRect().left, width: el.clientWidth,
    }));
    assert.ok(Math.abs(midDrag.left + 33) < 1 && Math.abs(midDrag.next - (midDrag.width - 33)) < 1);
    await touch('touchEnd');
    await centered();
    assert.equal(await loc('.preview-counter').textContent(), '2 / 4');
    await page.keyboard.press('ArrowRight');
    assert.equal(await loc(currentSlide + ' img').getAttribute('src'), photos[2]);
    await centered();
    await touch('touchStart', [swipeStart]);
    await touch('touchMove', [{x: 130, y: 400}]);
    await touch('touchEnd');
    await centered();
    assert.equal(await loc('.preview-counter').textContent(), '4 / 4');
    mark('viewerMany');
    await touch('touchStart', [{x: 100, y: 400, id: 1}, {x: 150, y: 400, id: 2}]);
    await touch('touchMove', [{x: 75, y: 400, id: 1}, {x: 175, y: 400, id: 2}]);
    await touch('touchEnd');
    assert.equal(await loc(currentSlide + ' img').evaluate(img => img.style.transform), 'scale(2)');
    await loc('.preview-close').click();
    mark('viewerZoom');

    assert.equal(await item(1).locator('.like-count').textContent(), '0');
    assert.equal(await item(1).locator('.comment-count').textContent(), '0');
    assert.equal(await item(1).locator('.feed-comments').count(), 0);
    assert.equal(await loc('#msg-badge').isHidden(), true);
    assert.equal(writeCount('/enter'), 0);
    assert.equal(events.length, 0);
    assert.equal(await loc('#no-more').isVisible(), true);
    mark('zero', 'guest', 'end');
    const privatePost = post(1, {display_likes: 3, user_liked: true, display_comments: 2, comments: [
      reply, {id: 202, content: '说好了。', reply_to_lxm: true},
    ]});
    first = payload([privatePost, post(2)]);
    await item(1).locator('.like-act').click();
    await modal.waitFor();
    assert.equal(writeCount('/like'), 0);
    assert.equal(await loc('.auth-modal-sheet').evaluate(el => getComputedStyle(el).backgroundImage.includes('249, 241, 252')), true);
    mark('login');
    await loc('#auth-modal-login-username').fill('abcdef');
    await loc('#auth-modal-login-password').fill('abc12345');
    await loc('[data-auth-modal-submit=login]').click();
    await item(1).locator('.comment-reply').waitFor();
    await endBoot();
    assert.equal(writeCount('/like'), 0);
    assert.equal(writeCount('/enter'), 1);
    assert.equal(await loc('#msg-badge').textContent(), '7');
    assert.equal(await item(1).locator('.like-act').getAttribute('aria-pressed'), 'true');
    assert.deepEqual(await item(1).locator('.comment-author').allTextContents(), ['我：', '林小梦回复 我：', '我回复 林小梦：']);
    mark('signedIn', 'badge', 'liked', 'replied');
    await item(1).locator('.like-act').click();
    await waitText('[data-post-id="1"] .like-count', '2');
    assert.equal(await item(1).locator('.like-act').getAttribute('aria-pressed'), 'false');
    mark('unliked');

    likeGate = deferred();
    const likes = writeCount('/like');
    await item(2).locator('.like-act').click();
    await item(2).locator('.like-act').click();
    await waitText('[data-post-id="2"] .like-count', '1');
    assert.equal(writeCount('/like'), likes + 1);
    mark('likePending');
    likeMode = 'failure';
    likeGate.release();
    likeGate = null;
    await toast('点赞失败');
    await waitText('[data-post-id="2"] .like-count', '0');
    mark('likeError');
    likeMode = 'unknown';
    await page.waitForTimeout(320);
    await item(2).locator('.like-act').click();
    await toast('未收到操作结果');
    await waitText('[data-post-id="2"] .like-count', '0');
    assert.equal(writeCount('/like'), likes + 2);
    mark('likeUnknown');
    likeMode = 'success';

    await item(1).locator('.comment-act').click();
    assert.equal(await input.inputValue(), '');
    assert.equal(await loc('#comment-count').textContent(), '0');
    assert.equal(await send.evaluate(el => el.classList.contains('active')), false);
    mark('commentEmpty');
    await input.fill('这束花很好看');
    assert.equal(await loc('#comment-count').textContent(), '6');
    assert.equal(await send.evaluate(el => el.classList.contains('active')), true);
    mark('commentReady');
    await input.fill('花'.repeat(201));
    assert.equal(await input.inputValue(), '花'.repeat(200));
    assert.equal(await loc('#comment-count').textContent(), '200');
    mark('commentLimit');
    await page.keyboard.press('Escape');
    await item(1).locator('.comment-reply').click();
    assert.equal(await input.getAttribute('placeholder'), '回复林小梦...');
    mark('reply');
    await input.fill('下次一起去。');
    commentGate = deferred();
    const pendingComment = page.waitForRequest(req => req.url().endsWith('/comments'));
    await send.click();
    assert.equal(await send.isDisabled(), true);
    assert.equal((await pendingComment).postDataJSON().reply_to_lxm, true);
    mark('sending');
    commentGate.release();
    commentGate = null;
    await loc('[data-comment-id="301"]').waitFor();
    await loc('#comment-panel').waitFor({state: 'hidden'});
    assert.equal(await loc('#comment-panel.show').count(), 0);
    assert.equal(await item(1).locator('.comment-count').textContent(), '3');
    assert.equal(await loc('[data-comment-id="301"]').textContent(), '我回复 林小梦：下次一起去。');
    assert.equal(await loc('.comment-reply-loading').count(), 0);
    mark('sent');
    await item(2).locator('.comment-act').click();
    await input.fill('保留这段输入');
    for (const [mode, message, key] of [
      ['failure', '评论发送失败', 'commentError'], ['rate', '等 30 秒', 'rate'], ['unknown', '未收到发送结果', 'unknown'],
    ]) {
      commentMode = mode;
      const count = writeCount('/comments');
      await send.click();
      await toast(message);
      assert.equal(await input.inputValue(), '保留这段输入');
      assert.equal(await loc('#comment-panel.show').count(), 1);
      assert.equal(writeCount('/comments'), count + 1);
      mark(key);
    }
    await page.keyboard.press('Escape');

    listGate = deferred();
    await pull();
    await loc('#pull-tip.show').waitFor();
    mark('pull');
    await pullEnd();
    await skeleton.first().waitFor();
    assert.equal(await skeleton.count(), 3);
    assert.equal(await item(1).count(), 1);
    mark('refresh');
    listGate.release();
    listGate = null;
    await skeleton.first().waitFor({state: 'detached'});
    await loc('#no-more').waitFor();
    assert.ok(events.length > 0);
    const beforeNew = s.requests.filter(request => request.path === '/api/feed/list').length;
    events.at(-1).write('data: {"type":"feed_new","delta":2}\n\n');
    await loc('#new-feed-bar.is-visible').waitFor();
    assert.equal(await loc('#new-feed-count').textContent(), '2');
    await loc('#new-feed-bar').click();
    await loc('#new-feed-bar.is-visible').waitFor({state: 'detached'});
    assert.equal(s.requests.filter(request => request.path === '/api/feed/list').length, beforeNew + 1);
    mark('newPosts');

    badge = 0;
    first = payload([]);
    await navigate();
    await loc('#state-empty').waitFor();
    await endBoot();
    assert.equal(await loc('#no-more').isHidden(), true);
    assert.equal(await loc('#msg-badge').isHidden(), true);
    assert.equal(await page.evaluate(() => AppShell.services.auth.snapshot().authenticated), true);
    mark('empty', 'badgeZero');
    badge = 109;
    first = payload([post(11, {content_text: long})], 'page2');
    next = payload([post(12, {city: ''}), post(13, {scheduled_publish_time: '2026-11-03T12:00:00'})]);
    readFailure = true;
    await navigate();
    await loc('#state-error').waitFor();
    await endBoot();
    assert.equal(await loc('#msg-badge').textContent(), '99+');
    readFailure = false;
    await loc('#btn-retry').click();
    await ready(11);
    mark('error', 'badge99');
    pageGate = deferred();
    const pendingPage = page.waitForRequest(req => req.url().includes('cursor=page2'));
    await paginate();
    await pendingPage;
    assert.equal(await loc('#no-more').isHidden(), true);
    assert.equal(await item(11).count(), 1);
    assert.equal(await item(12).count(), 0);
    assert.equal(await skeleton.count(), 0);
    mark('pagePending');
    pageFailure = true;
    pageGate.release();
    pageGate = null;
    await toast('下一页读取失败');
    assert.equal(await item(11).count(), 1);
    mark('pageError');
    pageFailure = false;
    await paginate();
    await ready(13);
    assert.deepEqual(await dates(), ['11月4日', '11月3日']);
    assert.equal(await loc('#no-more').isVisible(), true);
    await item(11).locator('.feed-expand').click();
    await page.evaluate(() => AppShell.router.navigate('/pages/settings.html'));
    await page.goBack();
    await ready(13);
    await endBoot();
    assert.equal(await item(11).locator('.feed-expand').textContent(), '收起');
    assert.deepEqual(await dates(), ['11月4日', '11月3日']);
    mark('returnRestore');

    header = {};
    first = payload([post(21, {image_urls: [slowPhoto]})]);
    imageGate = deferred();
    await navigate();
    await ready(21);
    assert.equal(await loc('#feed-home-city').isHidden(), true);
    assert.equal(await loc('#feed-signature').isHidden(), true);
    assert.match(await loc('#feed-avatar').getAttribute('src'), /base\.png$/);
    assert.match(await loc('#feed-hero').evaluate(el => el.style.backgroundImage), /bg_default\.png/);
    mark('header');
    assert.equal(await images(21).locator('img').evaluate(img => img.complete), false);
    assert.ok((await images(21).boundingBox()).height > 150);
    await endBoot();
    assert.equal(await images(21).locator('img').evaluate(img => img.complete), false);
    mark('imageWaiting');
    imageGate.release();
    imageGate = null;
    await images(21).locator('img').evaluate(img => img.decode());

    header = {...home, header_bg_url: '/bad-cover', header_avatar_url: '/bad-avatar'};
    anchor = reply.id;
    first = payload([post(31, {comments: [reply]})]);
    await page.evaluate(() => AppShell.router.navigate('/pages/feed.html?focus=unread_reply'));
    await loc('.comment-highlighted').waitFor({state: 'attached'});
    mark('unreadReply');
    await endBoot();
    assert.match(await loc('#feed-hero').evaluate(el => el.style.backgroundImage), /bad-cover/);
    assert.equal(await loc('#feed-hero').evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(42, 27, 74)');
    await page.waitForFunction(() => document.querySelector('#feed-avatar').src.endsWith('/base.png'));
    mark('coverFailed');
    header = home;

    badgeExpired = true;
    await navigate();
    await endBoot();
    await page.waitForFunction(() => !AppShell.services.auth.snapshot().authenticated);
    assert.equal(await modal.count(), 0);
    assert.equal(await loc('.feed-comments').count(), 0);
    mark('expired');
    await page.evaluate(token => localStorage.setItem('token', token), token);
    await navigate();
    await endBoot();
    likeMode = 'expired';
    await item(31).locator('.like-act').click();
    await modal.waitFor();
    await page.waitForFunction(() => !AppShell.services.auth.snapshot().authenticated);
    mark('expiredWrite');
    await loc('.auth-modal-close').click();

    await page.clock.setSystemTime(new Date(clock));
    first = payload([
      post(41, {scheduled_publish_time: '2026-11-04T10:00:00'}),
      post(42), post(43, {scheduled_publish_time: '2026-11-04T09:01:00'}),
      post(44, {scheduled_publish_time: '2026-11-04T09:00:00'}), post(45, {scheduled_publish_time: '2026-11-04T08:01:00'}),
      post(46, {scheduled_publish_time: '2026-11-04T08:00:00'}), post(47, {scheduled_publish_time: '2026-11-03T23:59:59'}),
      post(48, {scheduled_publish_time: '2026-11-02T20:00:00'}), post(49, {scheduled_publish_time: '2026-10-31T20:00:00'}),
      post(50, {scheduled_publish_time: '2025-12-31T12:00:00'}), post(51, {scheduled_publish_time: '', city: ''}),
      post(52, {scheduled_publish_time: '不可解析'}),
    ]);
    await navigate();
    await endBoot();
    const time = id => item(id).locator('.feed-time').allTextContents();
    assert.deepEqual(await time(41), ['刚刚']);
    assert.deepEqual(await time(42), ['1分钟前']);
    assert.deepEqual(await time(43), ['59分钟前']);
    assert.deepEqual(await time(44), ['1小时前']);
    assert.deepEqual(await time(45), ['1小时前']);
    assert.deepEqual(await time(46), ['2小时前']);
    assert.deepEqual(await time(48), ['2天前']);
    assert.deepEqual(await time(49), ['4天前']);
    assert.deepEqual(await time(50), ['308天前']);
    assert.deepEqual(await time(51), []);
    assert.deepEqual(await time(52), ['']);
    assert.deepEqual(await dates(), ['11月4日', '11月3日', '11月2日', '10月31日', '2025年12月31日']);
    mark('clockJust', 'clockMinutes', 'clockHours', 'clockDays', 'clockMissing', 'clockGrouped');
    await page.clock.setSystemTime(new Date('2026-11-03T16:00:01Z'));
    first = payload([post(53, {scheduled_publish_time: '2026-11-04T00:00:00'}), post(47, {scheduled_publish_time: '2026-11-03T23:59:59'})]);
    await navigate();
    await endBoot();
    assert.deepEqual(await time(53), ['刚刚']);
    assert.deepEqual(await time(47), ['昨天']);
    mark('clockYesterday');

    assert.deepEqual(s.errors, []);
    assert.equal(passed.size, 59);
    console.log('PASS ' + passed.size + '/59 Feed cases in real AppShell with controlled HTTP responses.');
    console.log([...passed].join(', '));
  } catch (error) {
    console.error('Passed before failure:', [...passed].join(', '));
    throw error;
  } finally {
    for (const event of events) event.end();
    for (const gate of [listGate, pageGate, imageGate, likeGate, commentGate]) gate?.release();
    await s.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
