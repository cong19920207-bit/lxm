/* 单条按住录音。正式发送由输入栏的发送队列接手。 */
(() => {
  'use strict'
  const RATE = 16000, LIMIT = 60 * RATE
  const endpoint = '/api/chat/voice/drafts'
  const stop = stream => stream?.getTracks().forEach(track => track.stop())
  const mic = () => navigator.mediaDevices.getUserMedia({audio:{channelCount:1},video:false})
  const noticeKey = user => 'chat_voice_notice:v1:' + user
  async function needsMicPermission() {
    try {
      const status = await navigator.permissions?.query({name:'microphone'})
      return status?.state === 'prompt' || status?.state === 'denied'
    } catch (_) {
      // 部分浏览器不支持查询麦克风权限，按住时仍由 getUserMedia 判定。
      return false
    }
  }
  const send = (s, data) => s.ws.send(JSON.stringify(data))
  const message = (s, text) => { if (s.valid()) s.explain(text) }

  function release(s, reuse = false) {
    clearTimeout(s.timer)
    if (s.track) {
      s.track.onmute = s.track.onended = s.track.onunmute = null
      s.track = null
    }
    stop(s.stream)
    s.stream = null
    s.endActivity?.()
    if (s.node) {
      s.node.port.onmessage = null
      s.node.onprocessorerror = null
      s.node.disconnect()
      s.node = null
    }
    s.source?.disconnect()
    s.source = null
    if (s.audio) {
      s.audio.onstatechange = null
      if (reuse) s.park(s.audio)
      else s.audio.close().catch(() => {})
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
      const time = s.started ? '00:' + String(seconds).padStart(2,'0') : '准备中'
      if (clock.textContent !== time) clock.textContent = time
      remaining.hidden = seconds < 50
      if (seconds >= 50) remaining.textContent = '还剩 ' + (60 - seconds) + ' 秒'
      const hint = s.inside ? '松开取消，滑回可继续' :
        s.started ? '松开发送，上滑后松手取消' : '计时开始后说话，松开取消'
      if (text.textContent !== hint) text.textContent = hint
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

  function attach({hold, icon, current, refresh, request, keyboard, explain, intent, apiBase, resources, account, activity, onRecording}) {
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
    let capture = null, revision = 0, disposed = false, requesting = null
    let temporaryNotice = null, permissionCheck = null
    // 只记住本账号已确认的说明。写入失败时沿用本页结果。
    function accepted(user) {
      if (temporaryNotice?.user === user) return temporaryNotice.value
      try { return localStorage.getItem(noticeKey(user)) === '1' } catch (_) { return false }
    }
    function remember(user, value) {
      try {
        if (value) localStorage.setItem(noticeKey(user),'1')
        else localStorage.removeItem(noticeKey(user))
        temporaryNotice = null
      } catch (_) { temporaryNotice = {user, value} }
    }
    const uploads = new Set()
    // 触屏下在明确点击时就解锁音频上下文。空闲时只复用已加载的处理器，
    // 不保留麦克风、音频源或上一条录音的节点。
    const touch = navigator.maxTouchPoints > 0
    const modules = new WeakMap()
    let idleAudio = null, idleTimer
    function discardAudio() {
      clearTimeout(idleTimer)
      idleAudio?.close().catch(()=>{})
      idleAudio = null
    }
    function park(audio) {
      if (!touch || disposed || document.hidden || hold.hidden || audio.state!=='running') {
        audio.close().catch(()=>{})
        return
      }
      discardAudio()
      idleAudio = audio
      idleTimer = setTimeout(discardAudio, 20000)
    }
    async function loadWorklet(audio) {
      const key = 'js/chat-voice-worklet.js'
      if (resources) await resources.verify(key)
      if (audio.state==='closed') return
      await audio.audioWorklet.addModule(resources ? resources.url(key) : '/static/'+key)
    }
    function audioContext() {
      clearTimeout(idleTimer)
      const audio = idleAudio || new (window.AudioContext || window.webkitAudioContext)()
      idleAudio = null
      // 有些移动浏览器要在取得麦克风后才会完成 resume，不能用它阻挡取麦。
      if (audio.state!=='running') void audio.resume().catch(()=>{})
      if (!modules.has(audio)) modules.set(audio,loadWorklet(audio).then(()=>true,()=>false))
      return audio
    }
    function warm() {
      if (!touch || disposed || document.hidden || capture || idleAudio) return
      try {
        const audio = audioContext()
        idleAudio = audio
        idleTimer = setTimeout(discardAudio,20000)
        modules.get(audio).then(ok=>{if (!ok && idleAudio===audio) discardAudio()})
      } catch (_) { /* 按住时仍可重试 */ }
    }
    function dismiss() {
      revision++
      notice.close()
      allow.disabled = false
    }
    function decline() { discardAudio(); dismiss(); keyboard() }
    skip.onclick = decline
    notice.oncancel = event => { event.preventDefault(); decline() }
    allow.onclick = async () => {
      const account = current()
      if (!account || allow.disabled) return
      const end = activity?.()
      if (end === false) return
      requesting = end
      const version = ++revision
      allow.disabled = true
      const valid = () => !disposed && version === revision && account === current()
      try {
        warm()
        const stream = await mic()
        stop(stream)
        if (!valid()) return
        remember(account,true)
        dismiss()
        explain('已获得麦克风权限，请重新按住说话')
      } catch (_) {
        if (!valid()) return
        remember(account,false)
        decline()
        explain('未获得麦克风权限，仍可打字和收听语音')
      } finally {
        if (requesting === end) requesting = null
        end?.()
      }
    }
    async function enter() {
      const user = current()
      if (!user || notice.open) return
      if (!accepted(user)) { notice.showModal(); return }
      warm()
      const check = permissionCheck = needsMicPermission()
      const required = await check
      if (check !== permissionCheck) return
      permissionCheck = null
      if (!required || disposed || user !== current() || hold.hidden) return
      abort()
      notice.showModal()
    }
    function dropDraft(s) {
      if (!s.did || s.dropSent || !s.valid()) return
      s.dropSent = true
      void request('DELETE', endpoint + '/' + encodeURIComponent(s.did)).catch(() => {})
    }
    function cancelled(s, reason='') {
      if (s.done) return
      if (s.submitted) { settle(s,null); return }
      s.done = true
      clearTimeout(s.connectTimer)
      if (s.node) s.node.port.postMessage('cancel')
      release(s)
      if (capture === s) {
        capture = null
        panel.paint(null)
        onRecording?.(false)
      }
      if (s.ws?.readyState === 1) {
        try { send(s, {type:'cancel'}); s.dropSent = true } catch (_) {}
      }
      s.ws?.close()
      dropDraft(s)
      clearRecording(s)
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
      clearTimeout(s.connectTimer)
      uploads.delete(s)
      s.ws?.close()
      if (!s.ended) dropDraft(s)
      const result = s.valid() && data?.draft_id === s.did ? data : null
      // 转写超时后只允许本人手动重试同一份、已经发完尾包的原声。绝不落盘。
      if (s.ended && s.valid() && (!result || result.state==='retryable') && !s.discarded) {
        s.pcm=s.pcm.slice(0,s.samples)
        s.item.retry=()=>retry(s)
      } else clearRecording(s)
      s.complete(result)
      if (!disposed && s.valid()) void refresh()
    }
    async function retry(s) {
      if (!s.done || !s.valid() || !s.pcm || !s.ended || s.discarded) return null
      const response=await request('POST',endpoint+'/'+encodeURIComponent(s.did)+'/retry',{})
      if (response?.code!==0 || response.data?.draft_id!==s.did || !response.data.ticket ||
          !s.valid() || !s.pcm || s.discarded) return null
      const next={...s, seq:0, sent:0, pending:[], done:false, connected:false, ended:false, ws:null}
      s.pcm=null
      for(let n=640;n<next.samples;n+=640) next.pending.push(n)
      next.pending.push(next.samples)
      const ready=new Promise(resolve=>{next.complete=resolve})
      watch(next)
      try { openStream(next,response.data.ticket) } catch (_) { settle(next,null) }
      return ready
    }
    function watch(s) {
      uploads.add(s)
      s.item.retry=null
      s.item.discard=()=>{
        s.discarded=true
        if (!s.done) settle(s,null)
        clearRecording(s)
      }
      s.timer=setTimeout(()=>settle(s,null),30000)
    }
    async function finish(s, count) {
      if (s.done || s.submitted) return
      if (!s.valid() || s.inside) { cancelled(s); return }
      if (count !== s.samples || count > LIMIT) { cancelled(s, '录音不完整，请重新录制'); return }
      if (count < RATE) { cancelled(s,'说话时间太短'); return }
      s.submitted = true
      if (account) {
        const sender=current()
        s.valid=()=>sender && sender===account()
      }
      release(s,true)
      capture = null
      panel.paint(null)
      const ready = new Promise(resolve => { s.complete = resolve })
      s.item = {client_message_id:s.id, voice_draft_id:s.did || null, duration_ms:Math.ceil(count * 1000 / RATE), ready,
        releasedAt:s.releasedAt ?? Math.round(performance.now()), limit:!s.released}
      watch(s)
      intent(s.item)
      onRecording?.(false)
      if (s.done) return
      try {
        const hash = await crypto.subtle.digest('SHA-256', s.pcm.subarray(0, count))
        if (s.done || !s.valid()) { settle(s,null); return }
        s.digest = Array.from(new Uint8Array(hash), n=>n.toString(16).padStart(2,'0')).join('')
        flush(s)
      } catch (_) { settle(s,null) }
    }
    function clearRecording(s) {
      clearTimeout(s.drain)
      s.pcm?.fill(0)
      s.pcm = null
      s.pending.length = 0
    }
    // 建连前只保存 PCM 的包边界和滑动事件。重放同一序列，末包确认后才发 end。
    function flush(s) {
      if (!s.connected || s.done || s.ended) return
      for (let index=0;index<s.pending.length;index++) {
        const part=s.pending[index]
        if (typeof part==='boolean') { send(s,{type:'zone',inside:part}); continue }
        if (s.ws.bufferedAmount > 256 * 1024) {
          if (!s.digest) throw new Error('slow')
          s.pending.splice(0,index)
          s.drain=setTimeout(()=>{
            try { flush(s) } catch (_) { settle(s,null) }
          },20)
          return
        }
        const bytes = new Uint8Array(s.pcm.buffer,s.sent*2,(part-s.sent)*2)
        const frame = new Uint8Array(bytes.length+4)
        new DataView(frame.buffer).setUint32(0,s.seq++)
        frame.set(bytes,4)
        s.ws.send(frame)
        s.sent = part
      }
      s.pending.length = 0
      if (s.digest) {
        send(s,{type:'end',seq:s.seq,samples:s.samples,inside:false,sha256:s.digest})
        s.ended = true
      }
    }
    function consume(s, data) {
      if (s.done || s.submitted) return
      if (!s.valid()) { cancelled(s); return }
      if (data?.type === 'started') {
        s.started = true
        clearTimeout(s.timer)
        s.timer = setTimeout(() => cancelled(s,'录音中断，请重新录制'),65000)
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
      s.pending.push(s.samples)
      try {
        flush(s)
      } catch (_) { cancelled(s,'连接中断，请重新录制'); return }
      panel.paint(s, block)
    }
    async function connect(s,terminal) {
      s.connectTimer = setTimeout(()=>cancelled(s,'连接超时，请重新录制'),15000)
      const result = await request('POST',endpoint,{
        client_message_id:s.id,terminal,can_record:true,mic_authorized:true,notice_accepted:true,pressed:true
      })
      if (result?.code!==0 || !result.data?.draft_id || !result.data.ticket) throw new Error('closed')
      s.did = result.data.draft_id
      if (s.done || !s.valid()) { dropDraft(s); cancelled(s); return }
      if (s.item) {
        s.item.voice_draft_id = s.did
        s.item.onDraft?.(s.did)
      }
      openStream(s,result.data.ticket)
    }
    function openStream(s,ticket) {
      const url = new URL(apiBase + endpoint + '/' + encodeURIComponent(s.did) + '/stream', location.href)
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
      const ws = s.ws = new WebSocket(url.href, ['chat.voice.v1', 'ticket.' + ticket])
      ws.onopen = () => {
        if (s.done || !s.valid()) { cancelled(s); return }
        try {
          if (ws.protocol !== 'chat.voice.v1') throw new Error('protocol')
          send(s,{type:'start',format:'pcm_s16le',rate:RATE,channels:1})
          clearTimeout(s.connectTimer)
          s.connected = true
          flush(s)
        } catch (_) { cancelled(s,'连接中断，请重新录制') }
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
      if (notice.open || !accepted(current())) { enter(); return }
      const endActivity = activity?.()
      if (endActivity === false) return
      const account = current(), epoch = revision
      const s = capture = {
        id: crypto.randomUUID(), pointer:e.pointerId, edge:hold.getBoundingClientRect().top - 48,
        samples:0, seq:0, sent:0, pending:[], inside:false, explain, park, endActivity,
        valid:()=>!disposed && account === current() && revision === epoch
      }
      const waiting = () => !s.done && !s.released && s.valid() && capture === s
      try {
        onRecording?.(true)
        hold.setPointerCapture(e.pointerId)
        explain('')
        panel.paint(s)
        s.timer = setTimeout(()=>cancelled(s,'准备超时，请重新按住'),15000)
        const audio = s.audio = audioContext()
        // 快速按下时先接住手势，权限检查结束前不取麦。
        if (permissionCheck) await permissionCheck
        if (!waiting()) { cancelled(s); return }
        const enabled = await refresh(true)
        if (!waiting() || !enabled) { cancelled(s,'当前无法录音，仍可打字'); return }
        const stream = await mic()
        if (!waiting()) { stop(stream); cancelled(s); return }
        s.stream = stream
        s.track = stream.getAudioTracks()[0]
        if (!s.track || s.track.readyState !== 'live') throw new Error('unavailable')
        const interrupt = () => { if (!s.released) cancelled(s,'录音已取消') }
        s.track.onended = interrupt
        s.track.onmute = () => { if (s.started) interrupt() }
        audio.onstatechange = () => { if (s.started && audio.state !== 'running') interrupt() }
        if (audio.state!=='running') void audio.resume().catch(interrupt)
        if (!await modules.get(audio)) throw new Error('worklet')
        if (!waiting()) { cancelled(s); return }
        function start() {
          if (!waiting() || s.node) return
          try {
            s.track.onunmute = null
            if (s.track.readyState!=='live') throw new Error('ended')
            s.pcm = new Int16Array(LIMIT)
            s.source = audio.createMediaStreamSource(stream)
            s.node = new AudioWorkletNode(audio,'chat-voice-input',{numberOfInputs:1,numberOfOutputs:0})
            s.node.port.onmessage = event => consume(s,event.data)
            s.node.onprocessorerror = () => cancelled(s,'录音中断，请重新录制')
            s.source.connect(s.node)
            void connect(s,enabled.terminal).catch(()=>cancelled(s,'当前无法录音，请重试'))
          } catch (_) { cancelled(s,'当前设备无法录音') }
        }
        if (s.track.muted) s.track.onunmute = start
        else start()
      } catch (err) {
        const denied = err?.name === 'NotAllowedError'
        // 系统授权框可能等到松手后才返回。只更新仍属本次身份的记录。
        if (denied && s.valid()) remember(account,false)
        if (s.done) return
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
      s.pending.push(inside)
      try { flush(s) } catch (_) { cancelled(s,'录音中断，请重新录制') }
    }
    function up(e) {
      const s = capture
      if (!s || s.pointer !== e.pointerId || s.released) return
      move(e)
      if (s.done) return
      if (!s.node || !s.started || s.inside) { cancelled(s); return }
      s.released = true
      s.releasedAt = Math.round(performance.now())
      clearTimeout(s.timer)
      s.timer = setTimeout(()=>cancelled(s,'录音不完整，请重新录制'),2000)
      s.node.port.postMessage('finish')
      stop(s.stream)
      s.stream = null
      s.endActivity?.()
    }
    function abort() {
      discardAudio()
      if (capture && !capture.released) cancelled(capture)
    }
    function interrupt() {
      permissionCheck = null
      abort()
      if (requesting) {
        requesting()
        requesting = null
        dismiss()
      }
    }
    function reset() {
      interrupt()
      discardAudio()
      if (capture) cancelled(capture)
      for (const s of uploads) settle(s,null)
      temporaryNotice = null
      dismiss()
    }
    const rules = new AbortController(), options={signal:rules.signal}
    // 只在按住说话按钮上接管单指手势。明确取消原生触摸动作，让浏览器及时处理
    // 已返回的能力检查。录音仍只由 pointerdown 启动，避免一次触摸开两次麦。
    hold.addEventListener('touchstart', event => {
      if (event.cancelable && event.touches.length === 1) event.preventDefault()
    }, {signal:rules.signal, passive:false})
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
      enter, reset, leave:interrupt, interrupt, busy:()=>Boolean(capture),
      destroy() {
        disposed = true
        interrupt()
        if (capture) cancelled(capture)
        if (!account) for (const s of uploads) settle(s,null)
        dismiss()
        rules.abort()
        panel.destroy()
        notice.remove()
      }
    }
  }
  window.ChatVoiceRecorder = {attach}
})()
