/* AppShell 与独立页共用。发送仅声明当前终端解析和播放协议的能力。 */
(function () {
  'use strict'
  const icon = name => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    (name === 'mic'
      ? '<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 10v1a7 7 0 0 0 14 0v-1M12 18v4M9 22h6"/>'
      : '<rect x="2" y="5" width="20" height="14" rx="3"/><path d="M6 9h.1M10 9h.1M14 9h.1M18 9h.1M6 12h.1M10 12h.1M14 12h.1M18 12h.1M8 15.5h8"/>') +
    '</svg>'

  function supportsPlayback() {
    return Boolean(document.createElement('audio').canPlayType?.('audio/mpeg') && window.URL?.createObjectURL)
  }
  function supportsRecording() {
    return Boolean(window.isSecureContext && window.crypto?.subtle && crypto.randomUUID && navigator.mediaDevices?.getUserMedia &&
      (window.AudioContext || window.webkitAudioContext) && window.AudioWorkletNode && window.WebSocket)
  }

  function mount({input, send, request, owner, login, authenticated, resized, intent, apiBase, resources, account, activity, onRecording}) {
    const bar = input.parentElement
    const mode = document.createElement('button')
    const hold = document.createElement('button')
    const note = document.createElement('div')
    mode.type = hold.type = 'button'
    mode.className = 'chat-voice-mode'
    hold.className = 'chat-voice-hold'
    hold.textContent = '按住说话'
    note.className = 'chat-voice-note'
    note.setAttribute('role', 'status')
    mode.hidden = hold.hidden = note.hidden = true
    input.before(mode)
    bar.append(hold)
    bar.before(note)

    let scope = null, user = null, serial = 0, spoken = false, cursor = null, disposed = false
    const active = () => !disposed && authenticated() && user && user === owner()
    function explain(message) {
      note.textContent = message || ''
      note.hidden = !message
    }
    function switchMode(next, focus = true) {
      if (next && !spoken) {
        cursor = [input.selectionStart, input.selectionEnd, input.selectionDirection]
        input.blur()
      }
      spoken = next
      input.hidden = send.hidden = spoken
      hold.hidden = !spoken
      mode.innerHTML = icon(spoken ? 'keyboard' : 'mic')
      mode.setAttribute('aria-label', spoken ? '切换为键盘输入' : '切换为语音输入')
      if (!spoken && focus) {
        input.focus({preventScroll:true})
        if (cursor) input.setSelectionRange(...cursor)
      }
      resized()
    }
    const recorder = window.ChatVoiceRecorder.attach({
      hold, icon, request, refresh, explain, intent, apiBase, resources, account, activity, onRecording,
      current:()=>active() ? user : null,
      keyboard:()=>switchMode(false)
    })
    function reset() {
      serial++
      user = scope = null
      recorder.reset()
      explain('')
      mode.hidden = true
      switchMode(false, false)
      cursor = null
    }
    async function refresh(beginning = false) {
      if (!authenticated()) { reset(); return false }
      if (user !== owner()) reset()
      if (recorder.busy() && !beginning) return false
      user = owner()
      const generation = ++serial
      let res
      try { res = await request('GET', '/api/chat/voice/capabilities') } catch (_) {}
      if (!active() || generation !== serial) return false
      scope = res?.code === 0 && res.data?.version === 1 ? res.data : null
      mode.hidden = scope?.can_record !== true
      const enabled = !mode.hidden && supportsRecording() && scope.protocol === 'chat.voice.v1' &&
        scope.format === 'pcm_s16le' && scope.rate === 16000 && scope.channels === 1 &&
        scope.min_seconds === 1 && scope.max_seconds === 60
      if (!enabled && spoken) switchMode(false, false)
      mode.setAttribute('aria-disabled', String(!enabled))
      explain(!mode.hidden && !enabled ? '设备不支持录音，仍可打字' + (supportsPlayback() ? '和收听语音' : '') : '')
      return enabled ? scope : false
    }
    mode.addEventListener('pointerdown', e => e.preventDefault())
    mode.addEventListener('click', () => {
      if (!authenticated()) { reset(); login(); return }
      if (!active() || mode.getAttribute('aria-disabled') === 'true') return
      explain('')
      switchMode(!spoken)
      if (spoken) recorder.enter()
      else recorder.leave()
    })
    switchMode(false, false)
    return {
      refresh, reset, notify:explain, interrupt:recorder.interrupt,
      declaration() {
        return {voice_capability: {version:1, can_play: Boolean(active() && scope && supportsPlayback())}}
      },
      destroy() {
        serial++
        disposed = true
        recorder.destroy()
        mode.remove()
        hold.remove()
        note.remove()
      }
    }
  }
  window.ChatVoiceInput = {mount}
})()
