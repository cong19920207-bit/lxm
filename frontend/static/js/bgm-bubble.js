/* Explicit page adapters; no automatic detection of arbitrary page content. */
(function () {
  'use strict'
  if (window.BgmBubble) return
  const sharedOverlays = '#auth-login-modal.is-open,.modal-overlay'
  const pages = Object.freeze({
    feed: { top: '.feed-hero-bar', bottom: '', avoid: '#feed-pins:not([hidden])', observe: '#feed-pins',
      overlays: '.preview-overlay,.feed-detail,.feed-fullscreen,#comment-mask.show,#comment-panel.show,#feed-boot-loading.is-visible' },
    diary: { top: '.diary-hero-bar', bottom: '', overlays: '' },
    memory: { top: '.nebula-top-bar', bottom: '#nebula-bottom-bar', overlays: '#nebula-sheet.is-open,#nebula-sheet-mask.is-open' },
    relationship: { top: '.rel-hero-bar', bottom: '', overlays: '.levelup-overlay' },
    chat: { top: '.chat-top-bar', bottom: '.input-area', overlays: '' },
    xingyu: { top: '.star-bar', bottom: '.wish-dock', overlays: '.wish-sheet',
      children: '[data-star-root],[data-star-content],.wish-view', attributes: ['open'] },
    pet: { top: '.pet-feature header', bottom: '.pet-feature .room-bottom,.pet-feature .page-footer', overlays: '',
      avoid: '.state-meters,.ball-grip,.pet-invitation-offer,.play-chooser,.growth-reminder,.scene-retry',
      children: '#pet-page,.pet-live,[data-pet-root],.pet-panel,.pet-controls,.pet-photo-controls' },
    settings: { top: '.settings-star-bar', bottom: '.logout-card', overlays: '', avoid: '.settings-item-action,.settings-item.clickable,.settings-expand-wrap.visible,.star-cleanup-card', observe: '#settings-private-sections,.settings-expand-wrap,.settings-page-body' }
  })
  let current
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value))
  const controlSize = 44
  function mount(page = window.BgmPage && window.BgmPage.getCurrent(), { slot, scroller } = {}) {
    if (current || !page || page.state().mode !== 'content') return current
    const name = location.pathname.split('/').pop().replace(/\.html$/, ''), config = pages[name]
    if (!config || !window.BgmRecord) return null
    const player = page.player, icon = window.BgmRecord.icon, overlaySelector = sharedOverlays + (config.overlays ? ',' + config.overlays : '')
    const observedSelector = [config.top, config.bottom, config.avoid, config.observe, config.children, '#auth-login-modal', '.modal-overlay', ...config.overlays.split(',').map(s => s.replace(/\.(is-open|is-visible|show)$/, ''))].filter(Boolean).join(',')
    const root = document.createElement('div'); root.className = 'bgm-bubble'; root.dataset.page = name
    const actions = document.createElement('div'); actions.className = 'bgm-bubble-actions'; actions.id = 'bgm-bubble-actions'; actions.hidden = true; actions.setAttribute('role', 'group'); actions.setAttribute('aria-label', '背景音乐控制')
    const title = document.createElement('div'); title.className = 'bgm-bubble-title'
    const titleText = document.createElement('span'); titleText.className = 'bgm-bubble-title-text'; title.append(titleText)
    const info = document.createElement('div'); info.className = 'bgm-bubble-info'
    const statusText = document.createElement('div'); statusText.className = 'bgm-bubble-status'; info.append(title, statusText)
    const controls = document.createElement('div'); controls.className = 'bgm-bubble-controls'
    const play = document.createElement('button'); play.type = 'button'; play.className = 'bgm-bubble-play'
    const next = document.createElement('button'); next.type = 'button'; next.className = 'bgm-bubble-next'; next.innerHTML = icon('next'); next.setAttribute('aria-label', '下一首'); next.title = '下一首'
    const close = document.createElement('button'); close.type = 'button'; close.className = 'bgm-bubble-close'; close.innerHTML = icon('power'); close.setAttribute('aria-label', '关闭本次音乐'); close.title = '关闭本次音乐'
    const collapse = document.createElement('button'); collapse.type = 'button'; collapse.className = 'bgm-bubble-collapse'; collapse.innerHTML = icon('close'); collapse.setAttribute('aria-label', '收起音乐控制'); collapse.title = '收起，不关闭音乐'
    controls.append(play, next, close); actions.append(info, controls)
    if (slot) {
      info.append(collapse)
      next.dataset.caption = '下一首'
      close.dataset.caption = '关闭音乐'
      close.setAttribute('aria-label', '关闭音乐')
    } else controls.append(collapse)
    // Each input type has one primary pointer. Keep its gesture until the resulting click
    // or the next primary press of the same type, including releases that produce no click.
    const gestures = new Map()
    let lastRelease = null
    const record = window.BgmRecord.create({ onActivate(event) {
      if (event.detail > 0) {
        const gesture = event.pointerId == null ? lastRelease : gestures.get(event.pointerType)
        if (gesture && (event.pointerId == null || gesture.id === event.pointerId)) {
          gestures.delete(gesture.type)
          if (lastRelease === gesture) lastRelease = null
          if (gesture.suppressClick) return
        }
      }
      setExpanded(!expanded)
    } })
    record.element.setAttribute('aria-controls', actions.id); record.element.setAttribute('aria-expanded', 'false'); root.append(actions, record.element)
    const safe = document.createElement('div'); safe.className = 'bgm-safe-insets'; safe.setAttribute('aria-hidden', 'true'); document.body.append(safe)
    let expanded = false, destroyed = false, frame = null, drag = null, ratio = page.state().bubble.y, bounds = null
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
    let titleAnimation = null, titleSignature = '', snapAnimation = null
    const cleanup = [], observed = new Set()
    function bind(target, event, callback, options) { target.addEventListener(event, callback, options); cleanup.push(() => target.removeEventListener(event, callback, options)) }
    function stopTitle() { if (titleAnimation) titleAnimation.cancel(); titleAnimation = null; titleSignature = '' }
    function syncTitle() {
      const distance = Math.max(0, titleText.scrollWidth - title.clientWidth)
      const active = expanded && root.isConnected && !root.hidden && !document.hidden && !reduced.matches && page.state().actual === 'playing' && distance > 1
      const key = active ? [titleText.textContent, distance, title.clientWidth].join('|') : ''
      if (key === titleSignature) return
      stopTitle()
      if (!active || typeof titleText.animate !== 'function') return
      const travel = distance / 20 * 1000, duration = 2000 + travel * 2
      titleAnimation = titleText.animate([
        { transform: 'translateX(0)', offset: 0 }, { transform: 'translateX(0)', offset: 1000 / duration },
        { transform: `translateX(-${distance}px)`, offset: (1000 + travel) / duration },
        { transform: `translateX(-${distance}px)`, offset: (2000 + travel) / duration },
        { transform: 'translateX(0)', offset: 1 }
      ], { duration, iterations: Infinity, easing: 'linear' })
      titleSignature = key
    }
    bind(reduced, 'change', syncTitle)
    function visible(node) {
      if (!node || !node.isConnected || node.hidden || node.getAttribute('aria-hidden') === 'true') return false
      const css = getComputedStyle(node), rect = node.getBoundingClientRect()
      return css.display !== 'none' && css.visibility !== 'hidden' && rect.width > 0 && rect.height > 0
    }
    function obscured() { return document.fullscreenElement || [...document.querySelectorAll(overlaySelector)].some(visible) }
    function setExpanded(value, focus = false) {
      expanded = value && root.isConnected && !root.hidden
      root.classList.toggle('is-expanded', expanded)
      actions.hidden = !expanded; record.element.setAttribute('aria-expanded', String(expanded))
      record.setLabel('背景音乐，' + statusText.textContent + '，' + (expanded ? '收起控制' : '展开控制'))
      if (!expanded) stopTitle()
      layout()
      if (focus && root.isConnected && !root.hidden) record.element.focus({ preventScroll: true })
    }
    function layout() {
      if (destroyed || !root.isConnected || root.hidden || drag?.holdingSnap) return
      const viewport = window.visualViewport, offsetTop = viewport ? viewport.offsetTop : 0, offsetLeft = viewport ? viewport.offsetLeft : 0
      const width = viewport ? viewport.width : innerWidth, height = viewport ? viewport.height : innerHeight
      const css = getComputedStyle(safe), safeTop = parseFloat(css.paddingTop) || 0, safeBottom = parseFloat(css.paddingBottom) || 0, safeRight = parseFloat(css.paddingRight) || 0, safeLeft = parseFloat(css.paddingLeft) || 0
      const size = root.getBoundingClientRect(), recordWidth = size.width, recordHeight = size.height
      if (slot) {
        // Keep the target in normal header flow. Only the popover follows the visible keyboard area.
        const right = Math.min(size.right, offsetLeft + width - safeRight - 6)
        const footer = document.querySelector(config.bottom)
        const bottom = Math.min(offsetTop + height - safeBottom, footer?.getBoundingClientRect().top ?? Infinity)
        actions.style.right = (size.right - right) + 'px'
        actions.style.maxWidth = Math.max(0, right - offsetLeft - safeLeft - 8) + 'px'
        actions.style.maxHeight = Math.max(0, bottom - size.bottom - 12) + 'px'
        syncTitle()
        return
      }
      let top = offsetTop + safeTop + 16, bottom = offsetTop + height - safeBottom - 16
      const header = config.top && document.querySelector(config.top)
      if (visible(header)) { const r = header.getBoundingClientRect(); if (r.bottom > offsetTop && r.top < offsetTop + 80) top = Math.max(top, r.bottom + 12) }
      const footer = config.bottom && document.querySelector(config.bottom)
      if (visible(footer)) { const r = footer.getBoundingClientRect(); if (r.top < bottom && r.bottom > top) bottom = Math.min(bottom, r.top - 14) }
      // The stored ratio always refers to the disc's space, so opening controls
      // does not move it. Only clamp when the expanded panel would hit an edge.
      const anchorMin = top + 7, anchorMax = bottom - recordHeight - 7
      const left = offsetLeft + safeLeft, right = offsetLeft + width - safeRight
      const view = { left: offsetLeft, top: offsetTop, height, width }
      // While held, follow the pointer across the viewport. Apply page exclusions only when docked.
      if (drag?.moved) {
        Object.assign(bounds, {anchorMin, anchorMax, viewport: view})
        root.style.left = clamp(drag.left, left, right - recordWidth) + 'px'
        root.style.top = clamp(drag.top, offsetTop + safeTop, offsetTop + height - safeBottom - recordHeight) + 'px'
        return
      }
      actions.style.maxWidth = Math.max(0, right - left - 32 - recordWidth - 24) + 'px'
      if (!expanded) actions.classList.add('is-measuring')
      const controlsWidth = controls.getBoundingClientRect().width
      controls.classList.toggle('is-compact', controlsWidth < controls.childElementCount * controlSize)
      const panel = actions.getBoundingClientRect()
      const panelCss = getComputedStyle(actions), dockLeft = root.dataset.side === 'left'
      // Use the final inward edge even during the panel's horizontal entrance animation.
      const panelLeft = dockLeft ? parseFloat(panelCss.left) : recordWidth - parseFloat(panelCss.right) - panel.width
      const panelTop = (recordHeight - panel.height) / 2
      if (!expanded) actions.classList.remove('is-measuring')

      const rects = [record.element.querySelector('.bgm-record-scale').getBoundingClientRect()]
      if (record.element.classList.contains('is-playing')) {
        const mark = record.element.querySelector('.bgm-record-playing-mark').getBoundingClientRect()
        if (mark.width && mark.height) rects.push(mark)
      }
      const disc = { left: Math.min(-7, ...rects.map(r => r.left - size.left)), right: Math.max(recordWidth + 7, ...rects.map(r => r.right - size.left)),
        top: Math.min(-7, ...rects.map(r => r.top - size.top)), bottom: Math.max(recordHeight + 7, ...rects.map(r => r.bottom - size.top)) }
      const open = { left: Math.min(disc.left, panelLeft), right: Math.max(disc.right, panelLeft + panel.width),
        top: Math.min(disc.top, panelTop), bottom: Math.max(disc.bottom, panelTop + panel.height) }
      const obstacles = config.avoid ? [...document.querySelectorAll(config.avoid)].filter(visible).map(node => node.getBoundingClientRect()) : []
      function dockSpace(footprint) {
        const x = dockLeft ? left + 16 - footprint.left : right - 16 - footprint.right
        const min = top - footprint.top, max = bottom - footprint.bottom
        const fits = min <= max && x + footprint.left >= left + 12 && x + footprint.right <= right - 12
        let intervals = fits ? [[min, max]] : []
        for (const r of obstacles) {
          if (r.left >= x + footprint.right + 6 || r.right <= x + footprint.left - 6) continue
          const low = r.top - footprint.bottom - 6, high = r.bottom - footprint.top + 6
          intervals = intervals.flatMap(([a, b]) => high <= a || low >= b ? [[a, b]] :
            [[a, Math.min(b, low)], [Math.max(a, high), b]].filter(([l, h]) => l <= h))
        }
        return { min, max, x, footprint, intervals }
      }
      const openSpace = dockSpace(open)
      if (controlsWidth < 2 * controlSize || !openSpace.intervals.length) {
        root.hidden = true; discardDrag(); setExpanded(false); record.setVisible(false); return
      }
      // Test feasibility with the whole panel, but keep the collapsed disc on its own anchor.
      const space = expanded ? openSpace : dockSpace(disc)
      bounds = { ...space, anchorMin, anchorMax, viewport: view }
      const desired = anchorMin + Math.max(0, Math.min(1, ratio)) * (anchorMax - anchorMin)
      const y = space.intervals.map(([a, b]) => Math.max(a, Math.min(b, desired))).sort((a, b) => Math.abs(a - desired) - Math.abs(b - desired))[0]
      root.style.left = bounds.x + 'px'; root.style.top = y + 'px'
      syncTitle()
      record.setVisible(true)
    }
    function schedule() { if (frame === null && !destroyed) frame = requestAnimationFrame(() => { frame = null; render(page.state()) }) }
    const pausable = s => s.intent === 'play' && !s.recoveryRequired && ['playing', 'loading', 'pausing'].includes(s.actual)
    function render(s) {
      if (destroyed) return
      if (!slot && !drag) {
        ratio = s.bubble.y
        root.dataset.side = s.bubble.x < 0.5 ? 'left' : 'right'
      }
      record.update(s)
      const removed = s.closed || s.destroyed || s.catalogStatus === 'empty' || s.blockers.includes('call') || s.blockers.includes('access')
      const hidden = removed || document.hidden || !!obscured()
      if (hidden) {
        discardDrag()
        setExpanded(false)
      }
      if (removed) root.remove()
      else if (!root.isConnected) (slot || document.body).append(root)
      root.hidden = hidden
      const status = s.actual === 'playing' ? s.capabilities && s.capabilities.muted ? '静音播放中' : '正在播放' : s.recoveryRequired ? '等待手动恢复' : s.actual === 'loading' || s.catalogStatus === 'loading' ? '正在加载' : '已暂停'
      record.setLabel('背景音乐，' + status + (expanded ? '，收起控制' : '，展开控制')); root.title = s.track ? s.track.name : '背景音乐'
      if (statusText.textContent !== status) statusText.textContent = status
      const name = s.track ? s.track.name : s.catalogStatus === 'loading' ? '正在加载音乐…' : '背景音乐'
      if (titleText.textContent !== name) { titleText.textContent = name; title.title = name }
      const label = pausable(s) ? '暂停音乐' : s.recoveryRequired ? '重试播放音乐' : '播放音乐'
      if (play.getAttribute('aria-label') !== label) { play.innerHTML = icon(pausable(s) ? 'pause' : 'play'); play.setAttribute('aria-label', label); play.title = label }
      if (slot) play.dataset.caption = pausable(s) ? '暂停' : s.recoveryRequired ? '重试播放' : '播放'
      play.disabled = s.blockers.length > 0
      next.disabled = !s.nextEnabled || s.blockers.length > 0 || s.recoveryRequired
      layout()
      record.setVisible(root.isConnected && !root.hidden)
    }
    play.onclick = () => pausable(player.state()) ? player.pause() : void player.play('bubble')
    next.onclick = () => void player.next()
    close.onclick = () => player.close()
    collapse.onclick = () => setExpanded(false, true)
    bind(document, 'pointerdown', event => { if (expanded && !root.contains(event.target)) setExpanded(false) }, true)
    bind(document, 'keydown', event => { if (expanded && event.key === 'Escape') { event.preventDefault(); setExpanded(false, true) } })
    if (slot && scroller) bind(scroller, 'scroll', () => { if (expanded) setExpanded(false) }, { passive: true })
    if (!slot) bind(record.element, 'pointerdown', event => {
      if (event.button !== 0 || !event.isPrimary || !bounds) return
      const gesture = { type: event.pointerType, id: event.pointerId, suppressClick: false }
      gestures.set(gesture.type, gesture)
      if (lastRelease?.type === gesture.type) lastRelease = null
      if (drag) return
      const holdingSnap = snapAnimation?.playState === 'running'
      if (holdingSnap) {
        // Pin the sampled frame while the pointer is held, including the pending pause frame.
        const time = snapAnimation.currentTime
        snapAnimation.pause()
        snapAnimation.currentTime = time
      }
      const rect = root.getBoundingClientRect()
      drag = { gesture, startX: event.clientX, startY: event.clientY,
        grabX: event.clientX - rect.left, grabY: event.clientY - rect.top, holdingSnap, moved: false }
      record.element.setPointerCapture(event.pointerId)
    })
    function moveDrag(event) {
      if (!drag.moved && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) <= 6) return
      if (drag.holdingSnap) { snapAnimation.cancel(); drag.holdingSnap = false }
      drag.moved = true
      drag.left = event.clientX - drag.grabX
      drag.top = event.clientY - drag.grabY
      event.preventDefault()
      if (expanded) setExpanded(false)
      else layout()
    }
    function handleDragPointer(event) {
      const gesture = gestures.get(event.pointerType)
      if (!gesture || gesture.id !== event.pointerId) return
      // Legacy MouseEvent clicks lack a pointerId. Remember the matching release even
      // when that drag was canceled and another input has since taken over.
      if (event.type === 'pointerup') lastRelease = gesture
      if (drag?.gesture !== gesture) return
      // A pending capture can be released before the browser dispatches got/lostpointercapture.
      if (!record.element.hasPointerCapture(event.pointerId)) return cancelDrag(event)
      moveDrag(event)
      if (event.type !== 'pointerup') return
      const { moved, holdingSnap } = drag
      drag = null
      if (!moved) {
        if (holdingSnap) { snapAnimation.play(); layout() }
        return
      }
      gesture.suppressClick = true
      const rect = root.getBoundingClientRect(), viewport = bounds.viewport
      const onLeft = rect.left + rect.width / 2 < viewport.left + viewport.width / 2
      const y = clamp((rect.top - bounds.anchorMin) / Math.max(1, bounds.anchorMax - bounds.anchorMin), 0, 1)
      page.setBubble({ x: onLeft ? 0 : 1, y })
      const distance = rect.left - root.getBoundingClientRect().left
      if (!reduced.matches && !root.hidden && Math.abs(distance) > 1 && root.animate) {
        snapAnimation = root.animate([{ transform: 'translateX(' + distance + 'px)' }, { transform: 'translateX(0)' }], { duration: 160, easing: 'ease-out' })
      }
    }
    function discardDrag() {
      if (!drag) return
      drag.gesture.suppressClick = true
      snapAnimation?.cancel()
      drag = null
    }
    function cancelDrag(event) {
      const gesture = gestures.get(event.pointerType)
      if (!gesture || gesture.id !== event.pointerId) return
      if (event.type === 'pointercancel') gesture.suppressClick = true
      if (drag?.gesture === gesture) { discardDrag(); render(page.state()) }
    }
    if (!slot) bind(document, 'pointermove', handleDragPointer, true)
    if (!slot) bind(document, 'pointerup', handleDragPointer, true)
    if (!slot) bind(document, 'pointercancel', cancelDrag, true)
    if (!slot) bind(record.element, 'lostpointercapture', cancelDrag)
    if (!slot) bind(record.element, 'keydown', event => {
      if (drag || !['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(event.key) || !bounds) return
      event.preventDefault()
      let x = root.dataset.side === 'left' ? 0 : 1
      if (event.key === 'ArrowLeft') x = 0
      else if (event.key === 'ArrowRight') x = 1
      else ratio = clamp(ratio + (event.key === 'ArrowUp' ? -.1 : .1), 0, 1)
      page.setBubble({ x, y: ratio })
    })
    bind(record.element, 'transitionend', schedule)
    // Observe only explicitly named page regions and modal roots, never canvas animation descendants.
    const mutations = new MutationObserver(() => { discover(); render(page.state()) })
    let resize = null
    try { if (window.ResizeObserver) resize = new ResizeObserver(schedule) } catch (_) {}
    function discover() {
      const nodes = new Set(document.querySelectorAll(observedSelector))
      if (nodes.size === observed.size && [...nodes].every(node => observed.has(node))) return
      mutations.disconnect(); observeOverlayParents()
      if (resize) for (const node of observed) resize.unobserve(node)
      observed.clear()
      for (const node of nodes) {
        observed.add(node)
        mutations.observe(node, { childList: !!config.children && node.matches(config.children),
          attributes: true, attributeFilter: ['class', 'style', 'hidden', 'aria-hidden', ...(config.attributes || [])] })
        if (resize) resize.observe(node)
      }
    }
    function observeOverlayParents() {
      mutations.observe(document.body, { childList: true })
      // AppShell overlays are owned by the page root, not appended to the document body.
      const pageRoot = document.querySelector('[data-app-page="' + name + '"]')
      if (pageRoot) mutations.observe(pageRoot, { childList: true })
    }
    observeOverlayParents(); discover()
    bind(window, 'resize', schedule); bind(window, 'scroll', schedule, { passive: true }); bind(document, 'visibilitychange', schedule); bind(document, 'fullscreenchange', schedule); bind(window, 'pageshow', schedule)
    if (window.visualViewport) { bind(visualViewport, 'resize', schedule); bind(visualViewport, 'scroll', schedule) }
    const unsubscribe = page.subscribe(render)
    current = Object.freeze({ record, element: root,
      inspect: () => ({ page: name, expanded, visible: root.isConnected && !root.hidden, ratio, bounds }),
      destroy() { if (destroyed) return; destroyed = true; drag = lastRelease = null; gestures.clear(); snapAnimation?.cancel(); stopTitle(); unsubscribe(); cleanup.forEach(fn => fn()); mutations.disconnect(); if (resize) resize.disconnect(); if (frame !== null) cancelAnimationFrame(frame); record.destroy(); root.remove(); safe.remove(); current = null } })
    return current
  }
  window.BgmBubble = Object.freeze({ mount, current: () => current })
  if (!window.AppShell) {
  window.addEventListener('bgm:ready', event => mount(event.detail))
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => mount(), { once: true }); else mount()
  }
})()
