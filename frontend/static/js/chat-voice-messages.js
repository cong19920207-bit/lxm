/* 以正式消息为单位播放与转文字。二进制、播放授权和正文不写浏览器存储。 */
(() => {
  'use strict'
  const endpoint=id=>'/api/chat/voice/'+encodeURIComponent(id)
  const isVoice=item=>item?.message_type==='voice' || item?.type==='voice'
  const speaker='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+
    '<path d="M3 9h4l5-4v14l-5-4H3z"/><path d="M16 8q3 4 0 8"/><path d="M19 5q6 7 0 14"/></svg>'
  function mount({list,current,request,download,activity,metric,refresh}) {
    let playing=null, generation=0, disposed=false
    const heard=new Set(), viewed=new Set(), pending=new Map()
    const active=(account,epoch)=>!disposed && account && current()===account && epoch===generation
    const key=(user,id)=>'chat_listened:'+user+':'+id
    // 增量时间线只含新消息。每次顺带核对最多 50 个未听标记，长历史轮换查询。
    let offset=0
    function listeningCheck() {
      const account=current(),epoch=generation
      const rows=Array.from(list.querySelectorAll('.voice-unheard'),dot=>dot.closest('.msg-row'))
        .filter(row=>row?.dataset.messageSource==='assistant' && /^[1-9]\d*$/.test(row.dataset.messageId))
      if (!account || !rows.length) {offset=0;return}
      if (offset>=rows.length) offset=0
      const batch=rows.slice(offset,offset+50).map(row=>({row,mid:row.dataset.messageId,id:row.dataset.voiceId}))
      offset=(offset+batch.length)%rows.length
      return {
        query:batch.map(m=>'&heard_id='+m.mid).join(''),
        apply(ids) {
          if (!active(account,epoch) || !Array.isArray(ids)) return
          const confirmed=new Set(ids.map(String))
          for (const {row,mid,id} of batch) {
            if (!confirmed.has(mid) || !row.isConnected || row.dataset.voiceId!==id || row.dataset.messageId!==mid) continue
            heard.add(id)
            row.querySelector('.voice-unheard')?.remove()
          }
        }
      }
    }
    async function acknowledge(account,id) {
      const k=key(account,id), epoch=generation
      if (!active(account,epoch) || pending.has(k)) return
      try {localStorage.setItem(k,'1')} catch (_) {}
      if (!navigator.onLine) return
      pending.set(k,epoch)
      try {
        const res=await request('POST',endpoint(id)+'/listened')
        if (active(account,epoch) && res?.code===0 && res.data?.id===id && res.data?.is_listened===true)
          localStorage.removeItem(k)
      } catch (_) { /* 只保留待交的本人音频 ID */ }
      finally { if (pending.get(k)===epoch) pending.delete(k) }
    }
    function resume() {
      const user=current()
      if (!user || disposed) return
      try {
        const prefix='chat_listened:'+user+':'
        for (const k of Object.keys(localStorage)) {
          if (!k.startsWith(prefix)) continue
          const id=k.slice(prefix.length)
          if (!/^[a-zA-Z0-9_-]{1,128}$/.test(id)) continue
          heard.add(id)
          void acknowledge(user,id)
        }
      } catch (_) {}
    }
    function stop() {
      const p=playing
      if (!p) return
      playing=null
      clearTimeout(p.watchdog)
      cancelAnimationFrame(p.frame)
      p.abort.abort()
      if (p.audio) {
        p.audio.onplaying=p.audio.onended=p.audio.onerror=p.audio.onpause=null
        p.audio.pause()
        p.audio.removeAttribute('src')
        p.audio.load()
      }
      if (p.url) URL.revokeObjectURL(p.url)
      p.button.classList.remove('is-playing','is-loading')
      p.button.setAttribute('aria-pressed','false')
      p.release?.()
    }
    function removed(row) {
      if (playing?.row===row) stop()
      const button=row.querySelector('.voice-play')
      if (!button) return
      button.disabled=true
      button.setAttribute('aria-label','语音已失效')
      button.textContent='语音已失效'
      row.querySelector('.voice-options')?.remove()
      row.querySelector('.voice-transcript')?.remove()
      row.querySelector('.voice-transcribe')?.remove()
      row.querySelector('.voice-unheard')?.remove()
      row.querySelector('.voice-error')?.remove()
    }
    async function play(row,id,button,error) {
      const before=playing?.button
      stop()
      if (button===before || button.disabled || !current() || document.hidden) return
      const release=activity?.()
      if (release===false) return
      const p=playing={row,button,release,abort:new AbortController(),account:current(),epoch:generation,click:performance.now()}
      const alive=()=>playing===p && active(p.account,p.epoch) && row.isConnected && !button.disabled
      const fail=()=>{
        if (alive()) {
          const retry=document.createElement('button')
          retry.type='button'
          retry.textContent='播放失败，点击重试'
          retry.onclick=()=>button.click()
          error.replaceChildren(retry)
        }
        if (playing===p) stop()
      }
      error.textContent=''
      button.classList.add('is-loading')
      p.watchdog=setTimeout(fail,15000)
      try {
        const path=endpoint(id)
        let audioData
        for (let i=0;i<2;i++) {
          const response=await download(path+'/play',p.abort.signal)
          if (!alive()) return
          if (response.status===410) return removed(row)
          const grant=response.ok ? await response.json() : null
          if (!alive()) return
          if (grant?.code!==0 || !grant.data?.ticket || grant.data.url!==path+'/audio') return fail()
          const file=await download(grant.data.url,p.abort.signal,grant.data.ticket)
          if (!alive()) return
          if (file.status===410) return removed(row)
          if (file.status===403 && !i) continue
          if (!file.ok) return fail()
          audioData=await file.blob()
          break
        }
        if (!alive()) return
        if (!audioData?.size) return fail()
        p.url=URL.createObjectURL(audioData)
        const audio=p.audio=new Audio()
        audio.preload='none'
        audio.onended=audio.onpause=()=>{if(playing===p)stop()}
        audio.onerror=fail
        audio.onplaying=()=>{
          if (!alive() || p.sounded) return
          const audible=()=>{
            if (!alive() || p.sounded) return
            if (audio.paused || audio.muted || !audio.volume || !(audio.currentTime>0)) {
              p.frame=requestAnimationFrame(audible)
              return
            }
            p.sounded=true
            clearTimeout(p.watchdog)
            button.classList.remove('is-loading')
            button.classList.add('is-playing')
            button.setAttribute('aria-pressed','true')
            metric?.('play',row,performance.now()-p.click)
            if (row.dataset.messageSource==='assistant' && !heard.has(id)) {
              heard.add(id)
              row.querySelector('.voice-unheard')?.remove()
              void acknowledge(p.account,id)
            }
          }
          audible()
        }
        audio.src=p.url
        await audio.play()
      } catch (_) {fail()}
    }
    function setupText(row,wrapper,playButton,id) {
      const options=document.createElement('button')
      options.type='button'
      options.className='voice-options'
      options.setAttribute('aria-label','语音操作')
      options.setAttribute('aria-expanded','false')
      options.textContent='•••'
      wrapper.append(options)
      const action=document.createElement('button')
      action.type='button'
      action.className='voice-transcribe'
      action.hidden=true
      action.textContent='转文字'
      const text=document.createElement('div')
      text.className='voice-transcript'
      text.hidden=true
      wrapper.after(action,text)
      const toggle=(open)=>{
        action.hidden=!open
        options.setAttribute('aria-expanded',String(open))
      }
      options.onclick=()=>toggle(action.hidden)
      let timer,x,y,held=false
      playButton.onpointerdown=e=>{
        if (!e.isPrimary || e.button!==0) return
        x=e.clientX;y=e.clientY;held=false
        clearTimeout(timer)
        timer=setTimeout(()=>{held=true;toggle(true)},500)
      }
      playButton.onpointermove=e=>{if(Math.hypot(e.clientX-x,e.clientY-y)>10)clearTimeout(timer)}
      playButton.onpointercancel=playButton.onpointerup=playButton.onpointerleave=()=>clearTimeout(timer)
      playButton.oncontextmenu=e=>{e.preventDefault();held=true;toggle(true)}
      playButton.addEventListener('click',e=>{
        if (held && e.detail) {held=false;e.stopImmediatePropagation()}
      },true)
      action.onclick=async()=>{
        if (action.disabled) return
        if (!text.hidden) {
          text.replaceChildren()
          text.hidden=true
          action.textContent='转文字'
          toggle(false)
          return
        }
        const user=current(),epoch=generation
        const error=row.querySelector('.voice-error')
        const valid=()=>active(user,epoch) && text.isConnected && !playButton.disabled
        action.disabled=true
        try {
          const result=await request('GET',endpoint(id)+'/transcript')
          if (!valid()) return
          const data=result?.data
          if (result?.code!==0 || data?.id!==id || !data.content?.trim()) throw Error('transcript')
          error.textContent=''
          if (row.dataset.messageSource==='user') {
            const title=document.createElement('strong')
            title.textContent='语音识别结果'
            text.append(title)
          }
          text.append(document.createTextNode(data.content))
          text.hidden=false
          action.textContent='收起文字'
          if (!viewed.has(id)) {
            viewed.add(id)
            metric?.('view',row)
            void request('POST',endpoint(id)+'/transcript-viewed').catch(()=>viewed.delete(id))
          }
        } catch (_) { if(valid()) error.textContent='暂时无法查看文字' }
        finally {action.disabled=false}
      }
    }
    function render(row,item) {
      if (!isVoice(item)) return
      const v=item.voice||{}, id=v.audio_id
      const body=row.querySelector('.msg-body'),bubble=row.querySelector('.msg-bubble')
      if (!body || !bubble) return
      const assistant=row.dataset.messageSource==='assistant'
      if (v.is_listened) heard.add(id)
      if (row.dataset.voiceId && (row.dataset.voiceId===id || !v.playable)) {
        if (!v.playable) removed(row)
        if (heard.has(id)) row.querySelector('.voice-unheard')?.remove()
        return
      }
      if (playing?.row===row) stop()
      body.querySelectorAll('.voice-options,.voice-transcribe,.voice-transcript,.voice-error').forEach(n=>n.remove())
      row.dataset.voiceId=id || 'unavailable'
      const tag=bubble.querySelector('.msg-unread-tag')
      bubble.replaceChildren()
      if (tag) bubble.append(tag)
      const wrap=bubble.closest('.voice-wrap') || document.createElement('div')
      wrap.className='voice-wrap'
      if (!wrap.contains(bubble)) {
        bubble.before(wrap)
        wrap.append(bubble)
      }
      bubble.classList.add('voice-bubble')
      const seconds=Math.max(1,Math.ceil((v.duration_ms || 0)/1000))
      const button=document.createElement('button')
      button.className='voice-play'
      button.type='button'
      button.setAttribute('aria-pressed','false')
      button.setAttribute('aria-label','播放或停止语音，'+seconds+'秒')
      button.innerHTML=speaker+'<span>'+seconds+'″</span>'
      bubble.style.setProperty('--clip-width',Math.min(220,86+Math.sqrt(seconds)*17)+'px')
      bubble.append(button)
      if (!id || !v.playable) {removed(row);return}
      if (assistant && !heard.has(id)) {
        const dot=document.createElement('i')
        dot.className='voice-unheard'
        dot.setAttribute('aria-label','未听')
        bubble.append(dot)
      }
      const error=document.createElement('div')
      error.className='voice-error'
      error.setAttribute('role','status')
      wrap.after(error)
      button.onclick=()=>play(row,id,button,error)
      if (v.transcript_available) setupText(row,wrap,button,id)
    }
    function notices(items) {
      for (const n of items||[]) {
        if (n.listening_notice!=='unconfirmed') continue
        const row=[...list.querySelectorAll('.msg-row.ai')].find(r=>r.dataset.messageId===String(n.message_id))
        if (!row || row.querySelector('.voice-listening-note')) continue
        const line=document.createElement('div')
        line.className='voice-listening-note'
        line.textContent='本次收听要求暂未确认，请重新告诉我。'
        row.querySelector('.msg-body').append(line)
      }
    }
    function feedback(row,item) {
      row.querySelector('.voice-failure')?.remove()
      if (!item?.failure_message) return
      const line=document.createElement('div')
      line.className='voice-failure'
      line.textContent=[item.failure_message,item.failure_note].filter(Boolean).join('。')
      line.dataset.groupId=item.group_id || ''
      row.querySelector('.msg-body').append(line)
      if (item.group_id) refreshRetry(row,item)
    }
    function refreshRetry(row,target) {
      const line=row.querySelector('.voice-failure')
      if (!line || !target.group_id || line.dataset.groupId!==target.group_id) return
      line.querySelector('.voice-quota')?.remove()
      if (target.retry_denied_reason==='limit') {
        const note=document.createElement('span')
        note.className='voice-quota'
        note.textContent='。本组重试次数已用完，请稍后再试'
        line.append(note)
      }
    }
    function bindRetry(row,bang) {
      const line=row.querySelector('.voice-failure')
      if (!line) return
      line.dataset.groupId=bang.dataset.groupId
      line.querySelector('button')?.remove()
      const button=document.createElement('button')
      button.type='button'
      button.textContent='重试'
      button.onclick=()=>{
        if (bang.isConnected && bang===row.querySelector('.msg-bang')) bang.click()
        else void refresh?.()
      }
      line.append(button)
    }
    function reset() {
      generation++
      offset=0
      stop()
      pending.clear()
      heard.clear()
      viewed.clear()
      list.querySelectorAll('.voice-transcript').forEach(n=>n.remove())
    }
    const rules=new AbortController()
    window.addEventListener('online',resume,{signal:rules.signal})
    window.addEventListener('pagehide',stop,{signal:rules.signal})
    document.addEventListener('visibilitychange',()=>{if(document.hidden)stop()},{signal:rules.signal})
    return {render,notices,feedback,bindRetry,refreshRetry,listeningCheck,resume,reset,stop,destroy(){disposed=true;rules.abort();reset()}}
  }
  window.ChatVoiceMessages={mount,isVoice}
})()
