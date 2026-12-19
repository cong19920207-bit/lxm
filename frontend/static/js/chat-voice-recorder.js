/* 单条按住录音。正式发送由输入栏的发送队列接手。 */
(() => {
  'use strict'
  const RATE = 16000, LIMIT = 60 * RATE
  const endpoint = '/api/chat/voice/drafts'
  const stop = stream => stream?.getTracks().forEach(track => track.stop())
  const mic = () => navigator.mediaDevices.getUserMedia({audio:{channelCount:1},video:false})
  const send = (s, data) => s.ws.send(JSON.stringify(data))
  const message = (s, text) => { if (s.valid()) s.explain(text) }

  function release(s) {
    clearTimeout(s.timer)
    if (s.track) {
      s.track.onmute = s.track.onended = null
      s.track = null
    }
    stop(s.stream)
    s.stream = null
    if (s.node) {
      s.node.port.onmessage = null
      s.node.onprocessorerror = null
      s.node.disconnect()
    }
    s.source?.disconnect()
    if (s.audio) {
      s.audio.onstatechange = null
      s.audio.close().catch(() => {})
      s.audio = null
    }
  }

  function showPanel(hold, icon) {
    const panel = document.createElement('div')
    panel.className = 'chat-capture'
    panel.hidden = true
    panel.innerHTML = '<div class="chat-capture-info"><div class="chat-capture-clock"><b></b><span hidden></span></div>' +
      '<div class="chat-capture-bars" aria-hidden="true">' + '<i></i>'.repeat(44) + '</div>' +
      '<div role="status"></div></div><div class="chat-capture-icon">' + icon('mic') + '</div>'
    const container = hold.closest('.input-area')
    container.before(panel)
    const clock = panel.querySelector('b'), remaining = panel.querySelector('span')
    const text = panel.querySelector('[role="status"]')
    const bars = Array.from(panel.querySelectorAll('i'))
    function paint(s, block) {
      container.classList.toggle('chat-capturing', Boolean(s))
      if (!s) {
        panel.hidden = true
        bars.forEach(bar => bar.style.height = '')
        return
      }
      panel.hidden = false
      panel.classList.toggle('chat-cancel-zone', s.inside)
      const seconds = Math.floor(s.samples / RATE)
      clock.textContent = s.started ? '00:' + String(seconds).padStart(2,'0') : '准备中'
      remaining.hidden = seconds < 50
      if (seconds >= 50) remaining.textContent = '还剩 ' + (60 - seconds) + ' 秒'
      text.textContent = s.inside ? '松开取消，滑回可继续' : '松开发送，上滑后松手取消'
      if (!block) return
      let peak = 0
      for (const n of block) peak = Math.max(peak, Math.abs(n))
      const bar = bars.shift()
      bar.style.height = (4 + 50 * Math.sqrt(peak / 32768)) + 'px'
      bar.parentElement.append(bar)
      bars.push(bar)
    }
    return {paint, destroy:()=>panel.remove()}
  }

  function attach({hold, icon, current, refresh, request, keyboard, explain, intent, apiBase, resources}) {
    const panel = showPanel(hold, icon)
    const notice = document.createElement('dialog')
    notice.className = 'chat-mic-notice'
    notice.setAttribute('aria-label','试一试语音消息')
    notice.innerHTML = '<div class="chat-mic-glyph">' + icon('mic') + '</div><h2>试一试语音消息</h2>' +
      '<p>按住说话时，录音会传给豆包转成文字。小梦还会参考语速、音量和可能的情绪，理解这次对话。</p>' +
      '<p>录满 1 秒后，在发送区松手即可发送。留在发送区录满 60 秒会自动发送。</p>' +
      '<p>上滑后按住不松手，仍会录音和识别，滑回可继续。在取消区松手或录满就会停止识别，清理临时录音，不发送消息。</p>' +
      '<p>已发送的语音随聊天记录保存，转写内容用于回复和整理记忆。</p>' +
      '<div class="chat-mic-actions"><button type="button">暂不使用</button><button type="button">继续</button></div>'
    hold.closest('.input-area').before(notice)
    const [skip, allow] = notice.querySelectorAll('button')
    let approved = null, capture = null, revision = 0, disposed = false
    const uploads = new Set()
    function dismiss() {
      revision++
      notice.close()
      allow.disabled = false
    }
    function decline() { dismiss(); keyboard() }
    skip.onclick = decline
    notice.oncancel = event => { event.preventDefault(); decline() }
    allow.onclick = async () => {
      const account = current(), version = ++revision
      if (!account || allow.disabled) return
      allow.disabled = true
      const valid = () => !disposed && version === revision && account === current()
      try {
        const stream = await mic()
        stop(stream)
        if (!valid()) return
        approved = account
        dismiss()
        explain('已获得麦克风权限，请重新按住说话')
      } catch (_) {
        if (!valid()) return
        decline()
        explain('未获得麦克风权限，仍可打字和收听语音')
      }
    }
    function enter() {
      if (!current() || approved === current()) return
      if (!notice.open) notice.showModal()
    }
    function dropDraft(s) {
      if (!s.did || s.dropSent || !s.valid()) return
      s.dropSent = true
      void request('DELETE', endpoint + '/' + encodeURIComponent(s.did)).catch(() => {})
    }
    function cancelled(s, reason='') {
      if (s.done) return
      s.done = true
      if (s.node) s.node.port.postMessage('cancel')
      release(s)
      if (capture === s) {
        capture = null
        panel.paint(null)
      }
      if (s.ws?.readyState === 1) {
        try { send(s, {type:'cancel'}); s.dropSent = true } catch (_) {}
      }
      s.ws?.close()
      dropDraft(s)
      s.pcm?.fill(0)
      if (reason) message(s,reason)
    }
    function settle(s, data) {
      if (s.done) return
      if (!s.submitted) {
        cancelled(s, '录音中断，请重新录制')
        return
      }
      s.done = true
      clearTimeout(s.timer)
      uploads.delete(s)
      s.ws?.close()
      const result = s.valid() && data?.draft_id === s.did ? data : null
      s.complete(result)
      if (s.valid()) void refresh()
    }
    async function finish(s, count) {
      if (s.done || s.submitted) return
      if (!s.valid() || s.inside) { cancelled(s); return }
      if (count !== s.samples || count > LIMIT) { cancelled(s, '录音不完整，请重新录制'); return }
      if (count < RATE) { cancelled(s,'说话时间太短'); return }
      s.submitted = true
      release(s)
      capture = null
      panel.paint(null)
      uploads.add(s)
      const ready = new Promise(resolve => { s.complete = resolve })
      const item = {client_message_id:s.id, voice_draft_id:s.did, duration_ms:Math.ceil(count * 1000 / RATE), ready}
      intent(item)
      s.timer = setTimeout(() => settle(s,null), 30000)
      try {
        const hash = await crypto.subtle.digest('SHA-256', s.pcm.subarray(0, count))
        if (s.done || !s.valid()) { settle(s,null); return }
        const sha256 = Array.from(new Uint8Array(hash), n=>n.toString(16).padStart(2,'0')).join('')
        send(s,{type:'end',seq:s.seq,samples:count,inside:false,sha256})
        s.ended = true
      } catch (_) { settle(s,null) }
      finally { s.pcm.fill(0); s.pcm = null }
    }
    function consume(s, data) {
      if (s.done || s.submitted) return
      if (!s.valid()) { cancelled(s); return }
      if (data?.type === 'started') {
        s.started = true
        panel.paint(s)
        return
      }
      if (data?.type === 'finished') {
        if (s.released || data.samples === LIMIT) void finish(s, data.samples)
        else cancelled(s,'录音中断，请重新录制')
        return
      }
      if (!(data instanceof ArrayBuffer) || !data.byteLength || data.byteLength % 2 ||
          data.byteLength > 1280 || s.samples + data.byteLength / 2 > LIMIT) {
        cancelled(s,'录音不完整，请重新录制')
        return
      }
      const block = new Int16Array(data)
      s.pcm.set(block, s.samples)
      s.samples += block.length
      const frame = new Uint8Array(data.byteLength + 4)
      new DataView(frame.buffer).setUint32(0,s.seq++)
      frame.set(new Uint8Array(data), 4)
      try {
        if (s.ws.bufferedAmount > 256 * 1024) throw new Error('slow')
        s.ws.send(frame)
      } catch (_) { cancelled(s,'连接中断，请重新录制'); return }
      panel.paint(s, block)
    }
    function open(s, ticket) {
      const url = new URL(apiBase + endpoint + '/' + encodeURIComponent(s.did) + '/stream', location.href)
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
      const ws = s.ws = new WebSocket(url.href, ['chat.voice.v1', 'ticket.' + ticket])
      ws.onopen = () => {
        if (s.done || !s.valid()) { cancelled(s); return }
        try {
          if (ws.protocol !== 'chat.voice.v1') throw new Error('protocol')
          send(s,{type:'start',format:'pcm_s16le',rate:RATE,channels:1})
          if (s.inside) send(s,{type:'zone',inside:true})
          s.source = s.audio.createMediaStreamSource(s.stream)
          s.node = new AudioWorkletNode(s.audio, 'chat-voice-input', {numberOfInputs:1,numberOfOutputs:0})
          s.node.port.onmessage = event => consume(s,event.data)
          s.node.onprocessorerror = () => cancelled(s,'录音中断，请重新录制')
          s.source.connect(s.node)
          clearTimeout(s.timer)
          s.timer = setTimeout(() => cancelled(s,'录音中断，请重新录制'), 65000)
        } catch (_) { cancelled(s,'当前设备无法录音') }
      }
      ws.onmessage = event => {
        if (s.done) return
        let data
        try { data = JSON.parse(event.data) } catch (_) {}
        settle(s, s.ended ? data : null)
      }
      ws.onclose = ws.onerror = () => settle(s,null)
    }

    async function begin(e) {
      if (disposed || capture || !current() || hold.hidden || e.button !== 0 || !e.isPrimary) return
      e.preventDefault()
      if (approved !== current()) { enter(); return }
      const account = current(), epoch = revision
      const s = capture = {
        id: crypto.randomUUID(), pointer:e.pointerId, edge:hold.getBoundingClientRect().top - 48,
        samples:0, seq:0, inside:false, explain,
        valid:()=>!disposed && account === current() && revision === epoch
      }
      const waiting = () => !s.done && !s.released && s.valid() && capture === s
      try {
        hold.setPointerCapture(e.pointerId)
        explain('')
        panel.paint(s)
        s.timer = setTimeout(()=>cancelled(s,'准备超时，请重新按住'),15000)
        const audio = s.audio = new (window.AudioContext || window.webkitAudioContext)()
        const [,enabled] = await Promise.all([audio.resume(),refresh(true)])
        if (!waiting() || !enabled) { cancelled(s,'当前无法录音，仍可打字'); return }
        const stream = await mic()
        if (!waiting()) { stop(stream); cancelled(s); return }
        s.stream = stream
        s.track = stream.getAudioTracks()[0]
        if (!s.track || s.track.readyState !== 'live' || s.track.muted) throw new Error('unavailable')
        const interrupt = () => { if (!s.released) cancelled(s,'录音已取消') }
        s.track.onended = s.track.onmute = interrupt
        audio.onstatechange = () => { if (audio.state !== 'running') interrupt() }
        let worklet = '/static/js/chat-voice-worklet.js'
        if (resources) {
          await resources.verify('js/chat-voice-worklet.js')
          worklet = resources.url('js/chat-voice-worklet.js')
        }
        if (!waiting()) { cancelled(s); return }
        await audio.audioWorklet.addModule(worklet)
        if (!waiting()) { cancelled(s); return }
        const result = await request('POST', endpoint, {
          client_message_id:s.id, terminal:enabled.terminal, can_record:true,
          mic_authorized:true, notice_accepted:true, pressed:true
        })
        if (result?.code !== 0 || !result.data?.draft_id) throw new Error('closed')
        s.did = result.data.draft_id
        if (!waiting()) { dropDraft(s); cancelled(s); return }
        s.pcm = new Int16Array(LIMIT)
        open(s,result.data.ticket)
      } catch (err) {
        if (s.done) return
        const denied = err?.name === 'NotAllowedError'
        if (denied) approved = null
        cancelled(s,denied ? '未获得麦克风权限，仍可打字和收听语音' : '当前无法录音，请重试')
        if (denied) keyboard()
      }
    }
    function move(e) {
      const s = capture
      if (!s || s.pointer !== e.pointerId || s.released) return
      const inside = e.clientY < s.edge
      if (s.inside === inside) return
      s.inside = inside
      panel.paint(s)
      if (s.ws?.readyState === 1) {
        try { send(s,{type:'zone', inside}) } catch (_) { cancelled(s,'录音中断，请重新录制') }
      }
    }
    function up(e) {
      const s = capture
      if (!s || s.pointer !== e.pointerId || s.released) return
      move(e)
      if (s.done) return
      if (!s.node || !s.started || s.inside) { cancelled(s); return }
      s.released = true
      clearTimeout(s.timer)
      s.timer = setTimeout(()=>cancelled(s,'录音不完整，请重新录制'),2000)
      s.node.port.postMessage('finish')
      stop(s.stream)
      s.stream = null
    }
    function abort() {
      if (capture && !capture.released) cancelled(capture)
    }
    function reset() {
      if (capture) cancelled(capture)
      for (const s of uploads) settle(s,null)
      approved = null
      dismiss()
    }
    const rules = new AbortController(), options={signal:rules.signal}
    hold.addEventListener('pointerdown',begin,options)
    hold.addEventListener('pointermove',move,options)
    hold.addEventListener('pointerup',up,options)
    for (const name of ['pointercancel','lostpointercapture']) {
      hold.addEventListener(name,e=>{if (capture?.pointer === e.pointerId) abort()},options)
    }
    hold.addEventListener('contextmenu',e=>e.preventDefault(),options)
    window.addEventListener('pagehide',abort,options)
    window.addEventListener('blur',abort,options)
    document.addEventListener('visibilitychange',()=>{if(document.hidden)abort()},options)
    return {
      enter, reset, busy:()=>Boolean(capture),
      destroy() {
        disposed = true
        reset()
        rules.abort()
        panel.destroy()
        notice.remove()
      }
    }
  }
  window.ChatVoiceRecorder = {attach}
})()
