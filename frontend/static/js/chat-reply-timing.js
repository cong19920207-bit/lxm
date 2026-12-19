/* 同一文档只使用一个单调时钟。观测丢失不参与重试、已读或登录决策。 */
(() => {
  'use strict'
  const clockId=crypto.randomUUID?.() || 'clock-'+Math.random().toString(36).slice(2)
  const now=()=>Math.round(performance.now())
  const safe=fn=>(...args)=>{try {return fn(...args)} catch (_) {}}
  function mount({current,post,findRow}) {
    let sample, sampling=false, epoch=0, last=0, broken=false
    const sent=new Set(), played=new Set(), inFlight=new Set()
    const life=new AbortController()
    function stamp() {
      const value=now()
      if (!Number.isSafeInteger(value) || value<last) broken=true
      last=value
      return value
    }
    function page() {
      return !navigator.onLine?'offline':document.hidden?'background':'foreground'
    }
    function changed() {
      for (const info of inFlight) {
        if (info.page!=='offline' && page()!=='foreground') info.page=page()
      }
    }
    window.addEventListener('offline',changed,{signal:life.signal})
    document.addEventListener('visibilitychange',changed,{signal:life.signal})
    const report=safe(data=>{
      if (!current() || life.signal.aborted) return
      void Promise.resolve(post(data)).catch(()=>{})
    })
    async function calibrate() {
      if (sampling || sample) return
      const user=current(), version=epoch
      sampling=true
      try {
        const start=stamp()
        const reply=await post({kind:'clock'})
        const end=stamp(), sampled=Date.parse(reply?.data?.sampled_at)
        if (user!==current() || epoch!==version || broken || !Number.isFinite(sampled) || end-start>120000) return
        sample={server_at_origin:sampled-Math.round((start+end)/2),uncertainty_ms:Math.ceil((end-start)/2)}
      } catch (_) {} finally {if (version===epoch) sampling=false}
    }
    function action(item,source,ts=stamp()) {
      const a=item.wait
      if (source==='retry_send') {
        if (!a) return
        a.action.source=source
        a.action.t0=ts
        a.firstPart=null
        a.generation=null
      } else {
        item.wait={action:{source,t0:ts,first:ts,pauses:[],failures:[]},page:page()}
      }
      inFlight.add(item.wait)
      void calibrate()
    }
    function queue(item,event) {
      const info=item.wait
      if (!info) return
      if (event==='pause') info.paused??=stamp()
      if (event==='resume' && info.paused!=null) {
        info.action.pauses.push([info.paused,stamp()])
        delete info.paused
      }
      if (event==='failed') info.action.failures.push(stamp())
      if (event==='cancel' || event==='failed') inFlight.delete(info)
    }
    function start(record,item) {
      if (record.operation==='resend') action(record,'retry_reply')
      else record.wait=item?.wait
    }
    function text(record,generation) {
      if (!record.wait || record.wait.firstPart) return
      const t5=stamp()
      record.wait.firstPart={generation,t5}
    }
    function showedText(record) {
      const first=record.wait?.firstPart
      if (first && first.t6==null && !document.hidden) first.t6=stamp()
    }
    function observe(record,status) {
      const info=record.wait
      const generation=status.accepted_generation_id || status.generation_id || info?.generation
      if (generation && info) info.generation=generation
      if (!generation) return
      const replaced=status.effective_generation_id && generation!==status.effective_generation_id
      const state=status.processing_state
      const outcome=replaced?'superseded':state==='pending'?'accepted':state
      if (!['accepted','success','failed','unverified','superseded'].includes(outcome)) return
      const envelope={kind:'reply',operation:record.operation,request_id:record.request_id,generation_id:generation,
        clock_id:clockId,page:broken?'clock_error':info?.page || 'restored',outcome}
      if (info && !broken) envelope.action={...info.action,...sample}
      if (info?.unknown && !sent.has(generation+':unverified')) {
        sent.add(generation+':unverified')
        report({...envelope,outcome:'unverified'})
      }
      const key=generation+':'+outcome
      if (sent.has(key)) return
      if (outcome==='success') {
        const messages=status.result?.messages
        if (!record.terminal || !status.result.round_id || !messages?.length) return
        const first=info?.firstPart
        const streamed=first?.generation===generation && !ChatVoiceMessages.isVoice(messages[0])
        const ready=messages.map(message=>{
          const row=findRow('assistant',message.id)
          if (!row?.isConnected || row.hidden || document.hidden) return false
          if (ChatVoiceMessages.isVoice(message)) return !!row.querySelector('.voice-play:not(:disabled)')
          return !!row.querySelector('.msg-content')?.textContent?.trim()
        })
        const index=messages.findIndex(ChatVoiceMessages.isVoice)
        const end=stamp()
        envelope.round_id=status.result.round_id
        envelope.t5=streamed?first.t5:(record.receivedAt ?? end)
        if (ready[0]) envelope.t6=streamed?(first.t6 ?? end):end
        if (index>=0 && ready[index]) envelope.voice=end
        if (ready.every(Boolean)) envelope.t7=end
      }
      if (outcome==='failed') {
        const shown=record.source_messages?.some(m=>findRow('user',m.id)?.querySelector('.voice-failure,.msg-sync-status,.msg-bang'))
        if (shown && !document.hidden) envelope.failure=stamp()
      }
      if (broken) {
        envelope.page='clock_error'
        delete envelope.action
        if (outcome==='success') return
      }
      if (record.terminal || replaced) inFlight.delete(info)
      sent.add(key)
      report(envelope)
    }
    function reset() {
      epoch++
      sent.clear();played.clear();inFlight.clear()
      sample=null;sampling=false
    }
    return {action:safe(action),queue:safe(queue),start:safe(start),text:safe(text),showedText:safe(showedText),
      observe:safe(observe),reset,stamp:safe(stamp),
      unknown:safe(record=>{if(record.wait) record.wait.unknown=true}),
      metric:safe((type,row,elapsed)=>{
        const id=row.dataset.voiceId
        if (type==='play' && id && !played.has(id) && Number.isFinite(elapsed) && elapsed>=0) {
          played.add(id)
          report({kind:'play',audio_id:id,elapsed_ms:Math.ceil(elapsed)})
        }
      }),
      destroy(){life.abort();reset()}
    }
  }
  window.ChatReplyTiming={mount}
})()
