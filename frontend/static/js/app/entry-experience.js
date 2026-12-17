import { tiltUnavailable, requestTiltPermission } from './tilt-permission.js';
import { loadingFor, populateLoadingParticles } from './entry-loading.js';
import { autoEntryDue, entryCatalog, entryRound } from './entry-copy.js';
import { EntryPerformance } from './entry-performance.js';

// Document owner: route remounts and BFCache do not create another opening.
export class EntryExperience {
  constructor({ shell, host = window, doc = document }) {
    Object.assign(this, { shell, host, doc });
    this.phase = 'loading'; this.epoch = 0; this.pending = true; this.cleanups = [];
    this.finished = new Promise(resolve => { this.resolveFinished = resolve; });
    this.pageReady = false; this.audioReady = false;
    this.startedAt = Date.now();
    this.preferences = host.HomePreferences;
    // A remembered sensor choice never starts listening before this visit's choice.
    this.preferences.writeTilt(false);
    this.element = doc.createElement('section');
    this.element.id = 'app-entry'; this.element.className = 'app-entry';
    this.element.tabIndex = -1;
    this.element.setAttribute('role', 'dialog'); this.element.setAttribute('aria-modal', 'true');
    this.element.setAttribute('aria-labelledby', 'app-entry-title');
    this.period = doc.documentElement.dataset.homeSceneMode === 'legacy' ? HomeDaylight.legacy : HomeDaylight.current();
    this.element.innerHTML = loadingFor(this.period);
    shell.overlayRoot.append(this.element);
    this.primary = this.element.querySelector('#app-entry-primary');
    this.primaryLabel = this.element.querySelector('#app-entry-primary-label');
    this.direct = this.element.querySelector('#app-entry-direct');
    this.note = this.element.querySelector('#app-entry-note');
    this.loadingStage = this.element.querySelector('.app-entry-progress-stage');
    this.layout = this.element.querySelector('.app-entry-actions');
    this.progress = this.element.querySelector('#app-entry-progress');
    this.progressFill = this.element.querySelector('#home-loading-bar-fill');
    this.progressPercent = this.element.querySelector('#home-loading-percent');
    this.loadingMessage = this.element.querySelector('#home-loading-message');
    this.status = this.element.querySelector('.app-entry-status');
    this.statusText = this.element.querySelector('#app-entry-status-text');
    this.trigger = this.element.querySelector('#app-entry-knock');
    this.skipAnimation = this.element.querySelector('#app-entry-skip-animation');
    this.listen(this.skipAnimation, 'click', () => {
      if (this.pending && this.playing && !this.doc.hidden) this.scene.stop('skipped');
    });
    this.retryButton = this.element.querySelector('#app-entry-retry');
    this.listen(this.retryButton, 'click', () => this.retry());
    populateLoadingParticles(this.element, host.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
    this.listen(this.loadingStage, 'transitionend', event => {
      if (event.target === this.loadingStage && event.propertyName === 'opacity') this.finishLoading();
    });
    for (const image of this.element.querySelectorAll('img')) {
      this.cleanups.push(HomeDaylight.retryLocal(image));
      this.listen(image, 'error', () => { image.hidden = true; });
    }
    if (this.period !== HomeDaylight.legacy) this.watchBackground();
    this.overlay = shell.services.overlays.register({ kind: 'entry', ownerId: 'document-entry',
      element: this.element, background: shell.root, open() {}, close() {} });
    this.overlay.open();
    this.setPhase('loading');
    this.setupPerformance();
    this.listen(this.primary, 'click', () => this.enter());
    this.listen(this.direct, 'click', () => this.skip());
    this.listen(doc, 'keydown', event => {
      if (!this.pending || this.phase === 'leaving' || event.key !== 'Tab') return;
      const buttons = this.layout.inert ? [this.retryButton, this.trigger, this.skipAnimation].filter(button => !button.hidden)
        : [this.primary, this.direct].filter(button => !button.disabled);
      if (!buttons.length) { event.preventDefault(); return; }
      const first = buttons[0], last = buttons.at(-1);
      if (event.shiftKey && (doc.activeElement === first || !this.element.contains(doc.activeElement))) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && (doc.activeElement === last || !this.element.contains(doc.activeElement))) { event.preventDefault(); first.focus(); }
    });
    this.unsubscribeAuth = shell.services.auth.subscribe(() => this.cancelPermission());
    this.readyTimer = host.setTimeout(() => this.ready(true), Math.max(0, 8000 - (Date.now() - this.startedAt)));
    this.watchPage();
    Promise.resolve(shell.services.audio.prepareEntry()).catch(() => {}).then(() => {
      if (!this.pending) return;
      this.audioReady = true; this.ready();
    });
    this.element.focus({ preventScroll: true });
  }
  listen(target, type, listener) { target.addEventListener(type, listener); this.cleanups.push(() => target.removeEventListener(type, listener)); }
  setPhase(phase) { this.phase = phase; this.element.dataset.phase = phase; this.doc.documentElement.dataset.appEntry = phase; }
  watchPage() {
    this.host.clearInterval(this.progressTimer);
    this.progressTimer = this.host.setInterval(() => this.ready(), 60);
  }
  watchBackground() {
    const pictures = HomeDaylight.backgroundLoader((period, image) => {
      if (!this.pending) return;
      const previous = this.element.querySelector('#home-loading-hero');
      image.id = previous.id;
      previous.replaceWith(image);
      HomeDaylight.retireImage(previous);
      this.period = period;
      // Keep the same performance, including its timer, text and retained last frame.
      this.scene?.setBackground(period, image.src);
    }, { localFallback: true });
    this.cleanups.push(pictures.cancel, HomeDaylight.watch(period => {
      if (period === this.period) pictures.cancel();
      else pictures.load(period);
    }));
  }
  setupPerformance() {
    this.catalog = entryCatalog(this.host, () => this.updatePrompt());
    this.startRound = entryRound(this.host);
    this.listen(this.trigger, 'click', () => this.knock());
    const reduced = this.host.matchMedia('(prefers-reduced-motion: reduce)');
    if (this.period === HomeDaylight.legacy || reduced.matches || !this.preferences.readMotion().enabled) return;
    // Only a new document can qualify. Waiting on this page never earns another play.
    this.autoPending = !this.doc.hidden && autoEntryDue(this.host, this.startedAt);
    const scene = this.scene = new EntryPerformance(this.doc, this.period);
    const images = [...this.element.querySelectorAll('.home-loading-bg img, #loading-avatar')];
    Promise.all([scene.ready, ...images.map(img => img.decode())]).then(([ready]) => {
      if (ready && this.pending && !scene.ended) {
        this.assetsReady = true;
        this.updatePrompt();
      }
    }).catch(() => { /* The original loading composition remains available. */ });
    const disable = () => {
      this.autoPending = false;
      this.assetsReady = false;
      scene.stop('cancelled');
      this.updatePrompt();
    };
    this.listen(reduced, 'change', event => { if (event.matches) disable(); });
    this.listen(this.host, 'storage', event => {
      if (event.key === this.preferences.motionKey && !this.preferences.readMotion(true).enabled) disable();
    });
  }
  updatePrompt() {
    if (!this.pending) return;
    const visible = !this.playing && !this.outcome && !this.loadingStage.hidden &&
      (this.phase === 'loading' || (this.phase === 'settling' && !this.loadingStage.classList.contains('is-fading')));
    this.trigger.hidden = !(visible && this.assetsReady && this.catalog.groups().length);
    const elapsed = Date.now() - this.startedAt;
    const message = this.playing ? '' : !this.trigger.hidden ? '轻触进度条，敲敲窗' :
      elapsed >= 3000 ? '正在准备页面…' : elapsed < 1500 ? '我在。别急。' : '马上就见面了。';
    if (this.loadingMessage.textContent !== message) this.loadingMessage.textContent = message;
  }
  knock() {
    this.updatePrompt();
    if (!this.pending || this.trigger.hidden || this.doc.hidden || !this.preferences.readMotion().enabled) return;
    this.autoPending = false;
    return this.startRound(this.catalog.groups(), pair => {
      const started = this.scene.play(this.element, pair, reason => {
        if (!this.pending || !this.playing) return;
        this.playing = false;
        this.skipAnimation.hidden = true;
        this.loadingStage.hidden = true;
        this.element.classList.add('has-outcome');
        this.outcome = reason;
        this.ready();
      });
      if (!started) {
        this.assetsReady = false;
        this.updatePrompt();
        return false;
      }
      this.playing = true;
      this.skipAnimation.hidden = false;
      if (this.phase === 'settling') this.resetChoice();
      this.updatePrompt();
      return true;
    });
  }
  // A template, error page or expired mount cannot stand in for the target.
  usable() {
    const slot = this.shell.router.current;
    if (slot?.phase !== 'mounted' || !slot.context.valid() || !slot.root.isConnected ||
        slot.root.classList.contains('app-route-error')) return false;
    if (slot.route.name === 'index' && this.host.HomeStartup?.phase !== 'ready') return false;
    const selector = slot.route.name === 'index' ? '[data-home-action]' :
      'button:not(:disabled),a[href],input:not(:disabled),[role="button"]';
    return [...slot.root.querySelectorAll(selector)].some(el =>
      !el.closest('[hidden],[aria-disabled="true"],.app-route-error') && !el.disabled &&
      el.getClientRects().length && this.host.getComputedStyle(el).visibility === 'visible');
  }
  prepared() {
    if (!this.pending || this.phase === 'leaving') return;
    this.pageReady = this.usable();
    if (!this.pageReady && this.shell.router.current?.phase === 'error') {
      this.cancelPermission();
      this.resetChoice();
    }
    this.ready();
  }
  resetChoice() {
    this.host.clearTimeout(this.progressFillTimer);
    this.host.clearTimeout(this.progressFadeTimer);
    this.layout.inert = true; this.layout.setAttribute('aria-hidden', 'true');
    this.layout.classList.remove('is-visible');
    this.primary.disabled = this.direct.disabled = true;
    this.loadingStage.classList.remove('is-fading');
    this.setPhase('loading');
    this.watchPage();
  }
  async retry() {
    if (!this.pending || this.retrying || this.retryButton.hidden) return;
    this.retrying = true;
    this.retryButton.hidden = true;
    this.statusText.textContent = '正在重新准备页面…';
    const { router, initialURL } = this.shell;
    try {
      await router.navigate(router.current?.route.url || initialURL, { replace: true, force: true, reason: 'retry' });
    } finally {
      this.retrying = false;
      if (this.pending) this.prepared();
    }
  }
  ready(force = false) {
    if (!this.pending || this.phase !== 'loading') return;
    const elapsed = Date.now() - this.startedAt;
    const slot = this.shell.router.current;
    if ((force || elapsed >= 8000) && !this.deadlineReached) {
      this.deadlineReached = true;
      // A mounted homepage already has navigation. Drop the optional scene wait only.
      if (slot?.route.name === 'index' && slot.phase === 'mounted' &&
          slot.context.valid() && this.host.HomeStartup?.phase !== 'ready') {
        this.host.HomeStartup?.complete(true);
        if (this.phase !== 'loading') return;
      }
    }
    if (!this.loadingStage.hidden && this.progressValue !== 100) {
      this.progressValue = Math.min(100, elapsed / 30);
      const percent = String(Math.round(this.progressValue));
      this.progressFill.style.width = this.progressValue + '%';
      this.progressPercent.textContent = percent + '%';
      this.progress.setAttribute('aria-valuenow', percent);
    }
    if (this.playing) return;
    this.pageReady = this.usable();
    this.updatePrompt();
    const failed = this.deadlineReached || slot?.phase === 'error';
    if (!this.pageReady && (this.outcome || failed || this.retrying)) {
      this.autoPending = false;
      this.loadingStage.hidden = true;
      this.trigger.hidden = true;
      this.status.hidden = false;
      const message = this.retrying ? '正在重新准备页面…' : failed ? '页面暂时无法打开，请重试。' : '正在准备页面…';
      if (this.statusText.textContent !== message) this.statusText.textContent = message;
      this.retryButton.hidden = !!this.retrying || !failed;
      return;
    }
    if (this.autoPending && elapsed >= 1000 && !this.trigger.hidden) {
      this.autoPending = false;
      // Recheck in case another tab started while these assets were loading.
      if (autoEntryDue(this.host) && this.knock()) return;
    }
    if (!this.pageReady || (!this.outcome && (elapsed < 3000 || (!this.audioReady && !this.deadlineReached)))) return;
    this.autoPending = false;
    this.status.hidden = this.retryButton.hidden = true;
    this.host.clearInterval(this.progressTimer);
    this.setPhase('settling');
    const reduced = this.host.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    this.element.querySelector('#home-loading-screen').setAttribute('aria-busy', 'false');
    if (this.outcome) {
      this.layout.classList.add('is-visible');
      this.finishLoading();
      return;
    }
    // Only the footer crossfades; keep artwork, text and mask mounted in place.
    this.progressFillTimer = this.host.setTimeout(() => {
      if (!this.pending || this.phase !== 'settling') return;
      this.trigger.hidden = true;
      this.loadingStage.classList.add('is-fading'); this.layout.classList.add('is-visible');
      this.progressFadeTimer = this.host.setTimeout(() => this.finishLoading(), reduced ? 180 : 650);
    }, reduced ? 0 : 500);
  }
  finishLoading() {
    if (!this.pending || this.phase !== 'settling') return;
    if (!this.usable()) { this.resetChoice(); return; }
    this.host.clearTimeout(this.progressFadeTimer);
    this.loadingStage.hidden = true; this.layout.inert = false; this.layout.removeAttribute('aria-hidden'); this.setPhase('choice');
    this.primaryLabel.textContent = '开启并进入'; this.primary.disabled = this.direct.disabled = false;
  }
  enter() {
    if (this.phase !== 'choice' || this.doc.hidden || !this.usable()) return;
    const run = ++this.epoch, identity = this.shell.services.auth.authEpoch;
    this.setPhase('permission'); this.primary.disabled = true; this.direct.disabled = true;
    this.primaryLabel.textContent = '等待授权…';
    // Invoke both privileged APIs in this click. Never await one before the other.
    const unavailable = this.period === HomeDaylight.legacy ? '旧背景模式不支持倾斜' : tiltUnavailable(this.preferences, this.host);
    const permission = unavailable ? Promise.resolve('unavailable') : requestTiltPermission(this.host);
    const music = this.shell.services.audio.enter({ music: true });
    Promise.resolve(music).catch(() => {}); // The player exposes its real failure/retry state.
    const current = () => this.pending && this.phase === 'permission' && run === this.epoch && !this.doc.hidden && identity === this.shell.services.auth.authEpoch;
    // Do not auto-enter behind a still-open system prompt. If the browser never
    // settles, expose an explicit skip after its existing permission wait budget.
    this.permissionTimer = this.host.setTimeout(() => {
      if (!current()) return;
      this.direct.disabled = false; this.note.textContent = '仍在等待系统授权，也可以直接进入。';
    }, 10000);
    Promise.resolve(permission).then(result => {
      if (!current()) return;
      if (result === 'granted') {
        const saved = this.preferences.writeTilt(true, true);
        this.preferences.reportTilt(saved.note ? 'unavailable' : 'waiting-data', saved.note || '轻转手机，正在等待方向数据…');
      } else {
        this.preferences.writeTilt(false);
        this.preferences.reportTilt('unavailable', unavailable || '未获得倾斜授权，可在设置中重试');
      }
      this.reveal();
    }, () => {
      if (!current()) return;
      this.preferences.writeTilt(false); this.preferences.reportTilt('unavailable', '倾斜授权暂不可用，可在设置中重试');
      this.reveal();
    });
  }
  skip() {
    if (!this.pending || this.phase === 'leaving' || this.layout.inert || this.direct.disabled || this.doc.hidden || !this.usable()) return;
    ++this.epoch; this.preferences.writeTilt(false); this.preferences.reportTilt('off', '已关闭');
    this.shell.services.audio.enter({ music: false }); this.reveal();
  }
  reveal() {
    if (!this.pending || this.phase === 'leaving') return;
    this.host.clearTimeout(this.readyTimer); this.host.clearTimeout(this.permissionTimer);
    this.host.clearTimeout(this.progressFillTimer); this.host.clearTimeout(this.progressFadeTimer);
    this.setPhase('leaving'); this.primary.disabled = true; this.direct.disabled = true;
    this.element.classList.add('is-leaving');
    const reduced = this.host.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    this.exitTimer = this.host.setTimeout(() => this.finish(), reduced ? 140 : 850);
  }
  finish() {
    if (!this.pending) return;
    this.pending = false; this.setPhase('done'); this.disposeView();
    // Home scene starts only after the veil has cleared, using the current angle as baseline.
    this.host.dispatchEvent(new Event('home-startup-change'));
    if (!this.doc.hidden) {
      const target = this.shell.overlayRoot.querySelector('.is-open button:not([disabled])') || this.shell.root.querySelector('button:not([disabled]), [tabindex="0"]');
      target?.focus({ preventScroll: true });
    }
    this.resolveFinished(true);
  }
  cancelPermission() {
    if (this.phase !== 'permission') return;
    ++this.epoch; this.host.clearTimeout(this.permissionTimer);
    this.shell.services.audio.holdEntry(); this.preferences.writeTilt(false);
    this.setPhase('choice'); this.primary.disabled = false; this.direct.disabled = false;
    this.primaryLabel.textContent = '开启并进入'; this.note.textContent = '授权已取消，可以重新开启或直接进入。';
  }
  suspend() {
    this.autoPending = false;
    if (this.phase === 'leaving') this.finish(); else this.cancelPermission();
  }
  disposeView() {
    this.scene?.stop();
    this.scene?.clear();
    this.scene = null;
    this.host.clearInterval(this.progressTimer);
    for (const timer of [this.readyTimer, this.permissionTimer, this.progressFillTimer, this.progressFadeTimer, this.exitTimer]) this.host.clearTimeout(timer);
    this.unsubscribeAuth?.(); for (const cleanup of this.cleanups.splice(0)) cleanup();
    this.overlay.dispose(); this.element.remove();
  }
  destroy() {
    if (this.phase === 'destroyed') return;
    ++this.epoch; this.pending = false; this.phase = 'destroyed';
    this.disposeView(); this.resolveFinished(false); delete this.doc.documentElement.dataset.appEntry;
  }
}
