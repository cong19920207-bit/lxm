/* 仅控制等待提示。发送队列、结果核实和真实回复都不等待动画。 */
(() => {
  'use strict'
  const LONG_WAIT = 25000
  const FADE_OUT = 300
  const between = (min, max) => min + Math.floor(Math.random() * (max - min + 1))

  // 每轮只抽取一次。输入、录音和重复的状态查询都不重置节奏。
  function schedule() {
    const windows = []
    let start = between(2000, 3000)
    while (start + 3000 <= LONG_WAIT) {
      const end = Math.min(start + between(3000, 5000), LONG_WAIT)
      windows.push({start, end})
      start = end + (windows.length === 1 ? between(2000, 3000) : between(4000, 6000))
    }
    return windows
  }

  function mount({list, input, label, active}) {
    const events = new AbortController()
    const online = label.textContent
    const spacer = document.createElement('div')
    spacer.className = 'chat-thinking-slot'
    spacer.setAttribute('aria-hidden', 'true')
    const row = document.createElement('div')
    row.className = 'msg-row ai chat-thinking-slot'
    row.setAttribute('aria-hidden', 'true')
    row.dataset.aiInFlight = '1'
    row.innerHTML = `
      <img class="msg-avatar" src="/static/images/avatar/default.png" alt="">
      <div class="msg-body">
        <div class="msg-bubble thinking-bubble">
          <div class="msg-content"><div class="loading-dots"><span></span><span></span><span></span></div></div>
        </div>
      </div>`

    let current = null, started = null, confirmed = false, windows = [], timer
    let composing = false, idleAt = 0, recording = false, sending = false

    function show(mode) {
      const text = mode === 'long' ? '思考中' : online
      if (label.textContent !== text) label.textContent = text
      if (mode === 'show') {
        row.classList.remove('is-fading')
        if (spacer.parentNode) spacer.replaceWith(row)
        else if (!row.parentNode) {
          const follow = ChatUnreadView.atBottom(list)
          list.append(row)
          if (follow) list.scrollTop = list.scrollHeight
        }
      } else if (mode === 'fade') {
        if (row.parentNode) row.classList.add('is-fading')
      } else if (mode === 'pause') {
        // 时间线要求消息行是列表的直接子节点。间歇只保留高度，不留空消息。
        if (row.parentNode) row.replaceWith(spacer)
      } else {
        row.remove()
        spacer.remove()
      }
    }

    function refresh() {
      clearTimeout(timer)
      if (!confirmed || !active() || sending) return show('off')
      if (recording || composing) return show('pause')
      const now = performance.now()
      const elapsed = now - started
      const next = (mode, delay) => {
        show(mode)
        timer = setTimeout(refresh, Math.ceil(delay))
      }
      if (idleAt > now) return next('pause', idleAt - now)
      if (elapsed >= LONG_WAIT) return show('long')
      for (const {start, end} of windows) {
        if (elapsed < start) return next('pause', start - elapsed)
        if (elapsed < end - FADE_OUT) return next('show', end - FADE_OUT - elapsed)
        if (elapsed < end) return next('fade', end - elapsed)
      }
      next('pause', LONG_WAIT - elapsed)
    }

    function watch(record, restored = false) {
      current = record
      confirmed = false
      started = restored && record ? performance.now() - Math.max(0, Date.now() - record.submitted_at) : null
      windows = []
      refresh()
    }
    function pending(record) {
      if (record !== current || confirmed || record.terminal || record.exhausted) return
      confirmed = true
      started ??= performance.now()
      if (!windows.length) windows = schedule()
      refresh()
    }
    function suspend(record = current) {
      if (record !== current) return
      confirmed = false
      refresh()
    }
    function finish(record) {
      if (record === current) watch(null)
    }
    function observe(record, status) {
      // 连发被合并时，前一笔的状态查询也可能先拿到本轮结果。
      if (record.terminal && status.effective_generation_id &&
          status.effective_generation_id === current?.effective_generation_id &&
          ['success','failed'].includes(status.processing_state)) return watch(null)
      const replaced = status.accepted_generation_id && status.effective_generation_id &&
        status.accepted_generation_id !== status.effective_generation_id
      if (record.terminal || replaced) finish(record)
      else if (status.admission_state === 'accepted' && status.processing_state === 'pending') pending(record)
      else suspend(record)
    }

    const options = {signal:events.signal}
    function edited() {
      idleAt = performance.now() + 3000
      refresh()
    }
    input.addEventListener('input', edited, options)
    input.addEventListener('compositionstart', () => { composing = true; refresh() }, options)
    input.addEventListener('compositionend', () => { composing = false; edited() }, options)

    return {
      watch, pending, observe, suspend, finish,
      sent() { idleAt = 0 },
      recording(value) { recording = value; refresh() },
      sending(value) { if (sending !== value) { sending = value; refresh() } },
      destroy() { events.abort(); watch(null) }
    }
  }
  window.ChatThinking = {mount}
})()
