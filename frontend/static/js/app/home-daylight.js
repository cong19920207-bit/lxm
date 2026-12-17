// Used by both the standalone page and the AppShell. No network work on import.
(function () {
  'use strict'
  const legacy = { id: 'legacy', url: '/static/images/Index/Index.png' }
  const blank = 'data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs='
  const retries = new WeakMap()
  const periods = [
    { end: 5,  id: 'deep',   label: '深夜', icon: 'moon', lamp: .36, url: '/static/images/home-scene/v4/background.deep.95799129e597.webp' },
    { end: 8,  id: 'dawn',   label: '清晨', icon: 'rise', lamp: 0,   url: '/static/images/home-scene/v4/background.dawn.7c76c132b1ee.webp' },
    { end: 12, id: 'day',    label: '上午', icon: 'sun',  lamp: 0,   url: '/static/images/home-scene/v4/background.day.3709ab27bad1.webp' },
    { end: 14, id: 'noon',   label: '中午', icon: 'sun',  lamp: 0,   url: '/static/images/home-scene/v4/background.noon.6440388f04db.webp' },
    { end: 18, id: 'pm',     label: '下午', icon: 'sun',  lamp: 0,   url: '/static/images/home-scene/v4/background.pm.1c3e2bc5db3b.webp' },
    { end: 20, id: 'sunset', label: '傍晚', icon: 'set',  lamp: .65, url: '/static/images/home-scene/v4/background.sunset.cd0976995da3.webp' },
    { end: 24, id: 'rain',   label: '晚上', icon: 'moon', lamp: 1,   url: '/static/images/home-scene/v4/background.c094490a4d8e.webp' },
  ]
  const sun = '<circle fill="#ffe6ab" cx="12" cy="12" r="5.3" stroke-width="1.45"/><path stroke-width="1.7" d="M12 1v2.1M12 20.9V23M1 12h2.1M20.9 12H23 M4.2 4.2l1.6 1.6 M18.2 18.2l1.6 1.6 M4.2 19.8l1.6-1.6 M18.2 5.8l1.6-1.6"/>'
  const horizon = '<path d="M5.9 16a6.1 6.1 0 0 1 12.2 0" fill="#fedc9c" stroke-width="1.35"/><path d="M1.3 16h21.4M5 20h14M2.5 10.4l1.8.9M21.5 10.4l-1.8.9M6.2 5.8l1.1 1.7M17.8 5.8l-1.1 1.7M12 2.5V5" stroke-width="1.7"/>'
  const icons = { sun, rise: horizon, set: horizon.replace('#fedc9c', '#ff966b') }

  // Beijing is UTC+8, independent of the visitor's timezone and DST.
  function clock(now) { return new Date(now + 8 * 3600000) }
  function current(now = Date.now()) {
    const hour = clock(now).getUTCHours()
    return periods.find(period => hour < period.end)
  }
  function watch(update) {
    let timer
    function refresh() {
      clearTimeout(timer)
      if (document.hidden) return
      const now = Date.now()
      update(current(now), clock(now))
      timer = setTimeout(refresh, 60000 - now % 60000)
    }
    document.addEventListener('visibilitychange', refresh)
    window.addEventListener('pageshow', refresh)
    refresh()
    return () => {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', refresh)
      window.removeEventListener('pageshow', refresh)
    }
  }

  // A missing or stalled OSS core image gets one retry from this build before
  // the existing five-second core deadline. Only the final error reaches the loader.
  function retryLocal(img) {
    const source = img.getAttribute('src') || ''
    if (!source.startsWith('https://') || !source.includes('/h5/home/')) return () => {}
    const base = source.includes('/avatars/') ? '/static/images/home-thumbnails/v2/' : '/static/images/home-scene/v4/'
    const retry = event => {
      clear()
      if (img.getAttribute('src') !== source || img.naturalWidth) return
      event?.stopImmediatePropagation()
      img.src = base + source.split('/').pop()
    }
    const timer = setTimeout(retry, 3000)
    function clear() {
      clearTimeout(timer)
      img.removeEventListener('error', retry, true)
      img.removeEventListener('load', clear)
      retries.delete(img)
    }
    img.addEventListener('error', retry, true)
    img.addEventListener('load', clear)
    retries.set(img, clear)
    return clear
  }

  function retireImage(img) {
    retries.get(img)?.()
    if (!img.complete) img.src = blank
  }

  // Keep the last good picture on screen. The opening and the mounted page
  // own separate requests because their lifetimes can end independently.
  function backgroundLoader(show, { localFallback = false } = {}) {
    let pending
    function cancel() {
      if (!pending) return
      const { img } = pending
      pending = null
      img.onload = img.onerror = null
      retireImage(img)
    }
    function load(period) {
      if (pending?.period === period && Date.now() - pending.started < 15000) return
      cancel()
      const img = new Image(853, 1844)
      img.alt = ''
      pending = { period, img, started: Date.now() }
      img.onerror = cancel
      img.onload = async () => {
        img.onload = img.onerror = null
        try {
          await img.decode()
        } catch {
          if (pending?.img === img) cancel()
          return
        }
        if (pending?.img !== img) return
        pending = null
        if (!document.hidden && period === current() && img.naturalWidth) show(period, img)
      }
      img.src = period.url
      if (localFallback) retryLocal(img)
    }
    return { load, cancel }
  }

  function theme(page, period) {
    page.dataset.homePeriod = period.id
    page.toggleAttribute('data-daylight', !period.lamp)
    const scene = page.querySelector('.home-scene')
    scene.dataset.lamp = String(period.lamp)
    scene.dispatchEvent(new Event('home-period-change'))
  }

  function prepare(scene, content) {
    const period = current()
    content.querySelector('.home-scene-background').setAttribute('src', period.url)
    theme(scene.closest('.h5-home-page'), period)
  }

  function mount(root, state) {
    const page = root.querySelector('.h5-home-page')
    const time = page.querySelector('#beijing-time')
    const label = page.querySelector('#beijing-period')
    const night = page.querySelector('#good-night')
    const icon = page.querySelector('.home-clock-moon')
    const moon = icon.innerHTML
    let fade
    function updateClock(period, date) {
      const pad = n => String(n).padStart(2, '0')
      time.innerHTML = pad(date.getUTCHours()) + '<span class="home-clock-colon">:</span>' + pad(date.getUTCMinutes())
      label.textContent = period.label
      night.classList.toggle('is-visible', period.icon === 'moon')
      if (icon.dataset.icon !== period.icon) {
        icon.dataset.icon = period.icon
        icon.setAttribute('viewBox', '0 0 24 24')
        icon.innerHTML = icons[period.icon] || moon
      }
    }
    function resetTheme() {
      delete page.dataset.homePeriod
      page.removeAttribute('data-daylight')
      pictures.cancel()
      fade?.cancel()
    }
    const pictures = backgroundLoader((period, next) => {
      if (state.disposed || state.sceneMode !== 'dynamic') return
      const previous = page.querySelector('.home-scene-background')
      fade?.cancel()
      next.className = 'home-scene-core home-scene-background'
      previous.replaceWith(next)
      if (previous.complete && previous.naturalWidth && next.animate &&
          window.HomeScene?.current?.motionEnabled !== false &&
          !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        previous.className = 'home-scene-outgoing'
        next.after(previous)
        fade = previous.animate([{opacity: 1}, {opacity: 0}], {duration: 1200, easing: 'ease-in-out', fill: 'forwards'})
        fade.onfinish = fade.oncancel = () => previous.remove()
      } else retireImage(previous)
      theme(page, period)
      const loader = root.querySelector('#home-loading-hero')
      if (loader) { loader.src = next.src; loader.hidden = false }
    })
    if (state.sceneMode === 'legacy') resetTheme()
    const stop = watch((period, date) => {
      updateClock(period, date)
      if (state.sceneMode === 'dynamic' && page.dataset.homePeriod !== period.id) pictures.load(period)
      else pictures.cancel()
    })
    window.addEventListener('home-scene-mode-change', resetTheme)
    return () => {
      stop()
      window.removeEventListener('home-scene-mode-change', resetTheme)
      pictures.cancel()
      fade?.cancel()
    }
  }

  globalThis.HomeDaylight = { legacy, current, prepare, mount, watch, retryLocal, retireImage, backgroundLoader }
})()
