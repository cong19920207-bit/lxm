/* 一页一个发送顺序。只有队首可以发起受理，回复等待仍由 ChatSubmissions 管理。 */
(() => {
  'use strict'
  const storageKey = 'chat_send_queue:v1'
  const draftPath = id => '/api/chat/voice/drafts/' + encodeURIComponent(id)
  const submission = id => '/api/chat/submissions/send/' + ChatSubmissions.encodeRequestId(id)
  const asSeconds = ms => Math.max(1,Math.ceil(ms/1000))
  const identifier = () => crypto.randomUUID?.() || 'chat-'+Date.now()+'-'+Math.random().toString(36).slice(2)
  const labels = {
    waiting:'等待发送', uploading:'发送中', preparing:'发送中', submitted:'发送中',
    exhausted:'仍在确认发送结果', abandoning:'放弃处理中', abandoned:'已放弃发送',
    failed:'发送失败', rejected:'请修改内容后重新发送', rerecord:'录音已失效，请重新录制', paused:'待本人确认'
  }
  const uncertain = '暂时无法确认是否已发送，请稍后再次核实'
  // 路由卸载后，已经松手的录音继续等待原连接。回到聊天页时由新页面接手。
  let handoff=null
  function clearPrivate() {
    handoff?.cancel()
    try { sessionStorage.removeItem(storageKey) } catch (_) {}
  }

  function mount({current, tracker, request, append, submit, scroll, ready, notify, verifyCapacity, timing, onSending}) {
    let owner=null, paused=false, entries=[], dialog=null
    const valid = item => owner && owner===current() && entries.includes(item)
    const head = () => entries.find(i=>!['failed','rejected','rerecord','abandoned'].includes(i.state))
    const byId = id => entries.find(i=>i.id===id)
    const persist = () => {
      if (!owner) return false
      try {
        // 仅同一标签页的待发草稿保留内容。发出后只持有身份，不保存音频、识别稿或凭据。
        if (!entries.length) clearPrivate()
        else sessionStorage.setItem(storageKey, JSON.stringify({owner,paused,items:entries.map(i=>({
          id:i.id, state:i.state, at:i.at, until:i.until, duration:i.duration, did:i.did,
          abandoning:i.abandoning, content:!i.duration && !i.sent ? i.content : undefined
        }))}))
        return true
      } catch (_) { return false }
    }
    const forget = item => {
      clearTimeout(item.timer)
      clearTimeout(item.expiry)
      item.clip?.discard?.()
      item.clip=null
      entries=entries.filter(i=>i!==item)
      item.row.querySelector('.chat-queue-state')?.remove()
    }
    function expire(item) {
      if (!valid(item) || item.sent) return
      item.pending=false
      clearTimeout(item.timer)
      item.clip?.discard?.()
      item.clip=null
      item.state='rerecord'
      item.detail='录音已过期，请重新录制'
      pump()
    }
    function armExpiry(item, data) {
      clearTimeout(item.expiry)
      const at=Date.parse(data?.expires_at) || item.at+600000
      item.expiry=setTimeout(()=>expire(item),Math.max(0,at-Date.now()))
    }
    function cancel(item) {
      if (!valid(item) || item.sent) return
      timing?.queue(item,'cancel')
      if (item.did && item.state!=='abandoned') void request('DELETE',draftPath(item.did)).catch(()=>{})
      forget(item)
      if (!head()) paused=false
      ChatTimeRows.remove(item.row)
      pump()
    }
    function confirmAbandon(item) {
      if (!valid(item) || dialog || item.state!=='exhausted') return
      const box=dialog=document.createElement('dialog')
      box.className='chat-mic-notice'
      box.setAttribute('aria-label','放弃本次发送')
      box.innerHTML='<h2>放弃本次发送？</h2><p>如果消息已发出，将保留原消息。后面的消息仍需你点「继续发送」。</p>'+
        '<div class="chat-mic-actions"><button type="button">返回</button><button type="button">确认放弃</button></div>'
      document.body.append(box)
      const [back,agree]=box.querySelectorAll('button')
      box.onclose=()=>{box.remove();if(dialog===box)dialog=null}
      back.onclick=()=>box.close()
      agree.onclick=()=>{
        if (agree.disabled) return
        agree.disabled=true
        box.close()
        if (valid(item) && item.state==='exhausted') void adjudicate(item,true)
      }
      box.showModal()
    }
    function draw() {
      const first=head()
      // 后一条还在上传、排队或准备时，上一轮的提示不能抢先出现。
      onSending?.(entries.some(i=>i.pending || i.state==='preparing' || (!paused && i.state==='waiting')))
      for (const i of entries) {
        const node=i.row.querySelector('.msg-body')
        let state=node.querySelector('.chat-queue-state')
        if (!state) {
          state=document.createElement('div')
          state.className='chat-queue-state'
          state.setAttribute('role','status')
          node.append(state)
        }
        const mode=paused && i.state==='waiting' ? 'paused' : i.state
        if (mode==='paused') timing?.queue(i,'pause')
        i.row.dataset.queue=mode
        const add=(text,fn)=>{
          const button=document.createElement('button')
          button.type='button'
          button.textContent=text
          button.onclick=()=>{
            if (!valid(i) || !button.isConnected) return
            fn()
          }
          state.append(button)
        }
        state.textContent=i.detail || labels[mode]
        if (mode==='paused') {
          if (i===first) add('继续发送',()=>{
            if (head()!==i || !paused || !tracker.active()) return
            entries.forEach(item=>timing?.queue(item,'resume'))
            paused=false
            pump()
          })
          else if (first?.sent) state.prepend('上一条还没确认，后续消息已暂停。')
        }
        if (mode==='exhausted') {
          add('再次核实',()=>recheck(i))
          if (Date.now()>=i.until) add('放弃本次发送',()=>confirmAbandon(i))
        }
        if (mode==='failed' && (i.duration || i.content)) add('重试发送',()=>retry(i))
        if (['paused','waiting','rerecord','rejected','failed'].includes(mode)) add('取消',()=>cancel(i))
        if (mode==='abandoned') add('移除',()=>cancel(i))
      }
    }
    function render() { persist(); draw() }
    function exhaust(item) {
      if (!valid(item) || !item.sent || item.state==='abandoning') return
      paused=true
      item.state='exhausted'
      render()
    }
    function release(item) {
      if (!valid(item)) return
      if (Date.now()>=item.until) paused=true
      dialog?.close()
      delete item.row.dataset.queue
      item.row.classList.remove('chat-recording-local')
      forget(item)
      if (!head()) paused=false
      render()
      queueMicrotask(pump)
    }
    function finishRecord(item) {
      const r=tracker.records.get('send:'+item.id)
      if (r) {
        r.terminal=true
        r.controller?.abort()
        r.bubble?.removeRow()
        tracker.save()
      }
      item.row.querySelector('.msg-sync-status')?.remove()
      item.sent=false
    }
    async function adjudicate(item, write) {
      if (!valid(item) || item.state!=='exhausted' || !tracker.active()) return
      item.state='abandoning'
      item.abandoning=true
      item.detail=''
      render()
      const res=await call(write?'POST':'GET',submission(item.id)+'/abandon',write?{}:undefined)
      if (!valid(item)) return
      const data=res?.code===0 && res.data
      if (data?.abandon_state==='abandoned') {
        finishRecord(item)
        item.state='abandoned'
        item.content=item.did=null
        item.clip?.discard?.()
        item.clip=null
        item.row.querySelector('.msg-bubble').textContent='已放弃发送'
        item.detail='此条不会发送'
        if (!head()) paused=false
        render()
      } else if (data?.abandon_state==='accepted' && data.accepted_generation_id) {
        item.row.querySelector('.msg-bubble').textContent ||= '消息已发送'
        notify('消息已发送')
        release(item)
        tracker.recheck('send',item.id)
      } else {
        item.state='exhausted'
        item.detail=uncertain
        render()
        tracker.recheck('send',item.id)
      }
    }
    function recheck(item) {
      if (item.abandoning) void adjudicate(item,false)
      else tracker.recheck('send',item.id)
    }
    function failed(item,detail,permanent=false) {
      if (!valid(item)) return
      timing?.queue(item,'failed')
      if (item.sent) {
        if (Date.now()>=item.until) paused=true
        finishRecord(item)
      }
      item.state=permanent?(item.duration?'rerecord':'rejected'):'failed'
      // 不可原样重试的文字仅在当前页展示错误，不把已经拒绝的正文保存成待发草稿。
      if (item.state==='rejected') item.content=null
      item.detail=detail
      if (permanent) { item.clip?.discard?.();item.clip=null }
      pump()
    }
    async function call(method,path,body) {
      const controller=new AbortController()
      const timer=setTimeout(()=>controller.abort(),tracker.timing.text_status_probe_timeout_ms)
      try { return await request(method,path,body,controller.signal) }
      catch (_) { return null }
      finally { clearTimeout(timer) }
    }
    async function checkVoice(item,manual) {
      if (!item.did) return failed(item,'缺少完整录音，请重新录制',true)
      const res=await call('GET',draftPath(item.did))
      if (!valid(item) || item.state!=='preparing') return false
      const data=res?.code===0 && res.data
      if (!data || data.draft_id!==item.did) {
        failed(item,'暂时无法核实录音，请稍后重试')
        return false
      }
      if (Date.parse(data.expires_at)<=Date.now() || ['expired','rerecord','cancelled'].includes(data.state)) {
        failed(item,'录音已失效，请重新录制',true)
        return false
      }
      armExpiry(item,data)
      if (data.state==='ready' && data.can_submit) return true
      if (data.state==='retryable' && !item.clip?.retry) {
        failed(item,'缺少完整录音，请重新录制',true)
        return false
      }
      if (manual && data.state==='retryable') {
        const result=await item.clip.retry()
        if (!valid(item) || item.state!=='preparing') return false
        if (result?.draft_id===item.did && result.state==='ready' && result.can_submit) return true
      }
      failed(item,'语音未发送，请手动重试')
      return false
    }
    function retry(item) {
      if (item.state!=='failed' || !tracker.active()) return
      timing?.action(item,'retry_send')
      entries=entries.filter(i=>i!==item)
      entries.push(item)
      ChatTimeRows.remove(item.row)
      item.row.dataset.createdAt=String(Date.now())
      ChatTimeRows.insert(item.list,[item.row])
      item.detail=''
      item.manual=true
      item.state='waiting'
      item.actionAt=Date.now()
      pump()
    }
    async function begin(item) {
      item.state='preparing'
      render()
      const stillHere=()=>valid(item) && item.state==='preparing' && !paused && tracker.active()
      try {
        if (item.duration && (item.manual || item.restored)) {
          if (!await checkVoice(item,item.manual) || !stillHere()) return
        }
        if (tracker.pendingIds.size>=5) {
          await verifyCapacity()
          if (!stillHere()) return
          if (tracker.pendingIds.size>=5) return failed(item,'有 5 条消息正在处理，请稍后再发')
        }
        const result=await call('POST',submission(item.id)+'/prepare',item.did?{voice_draft_id:item.did}:{})
        if (!stillHere()) return
        const data=result?.data
        const start=Date.parse(data?.prepared_at), until=Date.parse(data?.window_until)
        if (result?.code!==0 || data?.request_id!==item.id || data.operation!=='send' ||
            !Number.isFinite(start) || !Number.isFinite(until) || start>=until) {
          return failed(item,'未能准备发送，请稍后重试')
        }
        if (until<=Date.now()) return failed(item,'发送确认时间已过，请重新发送',true)
        item.sent=true
        item.until=until
        item.state='submitted'
        clearTimeout(item.expiry)
        if (!persist()) { item.sent=false;return failed(item,'无法保存发送状态，请检查浏览器存储') }
        draw()
        submit(item,{start,until})
      } catch (_) {
        if (valid(item) && !item.sent) failed(item,'暂时无法发送，请稍后重试')
      }
    }
    function pump() {
      if (!owner || owner!==current()) return
      const item=head()
      render()
      if (!item || paused || !tracker.active() || item.state!=='waiting') return
      if (item.pending) {
        item.state='uploading'
        render()
        return
      }
      void begin(item)
    }
    function create(data) {
      const text=data.duration?'[语音] '+asSeconds(data.duration)+'秒':data.content || '正在核实发送结果'
      const row=append(text,'uploading')
      row.dataset.requestId=data.id
      if (data.duration) row.classList.add('chat-recording-local')
      const item={...data,row,list:row.parentNode}
      entries.push(item)
      return item
    }
    function watchClip(item,clip) {
      clip.onDraft=did=>{ if (valid(item)) { item.did=did; persist() } }
      armExpiry(item)
      const completed=result=>{
        if (!valid(item) || !item.pending) return
        clearTimeout(item.timer)
        item.pending=false
        item.did=clip.voice_draft_id
        if (!item.did || result?.state==='rerecord') return failed(item,'没听清，重新录制',true)
        if (!result || result.draft_id!==item.did || result.state!=='ready' || !result.can_submit) {
          return failed(item,'语音未发送，请手动重试')
        }
        armExpiry(item,result)
        item.state='waiting'
        pump()
      }
      item.timer=setTimeout(()=>completed(null),Math.max(0,item.at+10000-Date.now()))
      clip.ready.then(completed,()=>completed(null))
    }
    function enqueue(content,clip,pressedAt) {
      if (!ready() || owner!==current() || !owner) {
        clip?.discard?.()
        notify('聊天连接准备中，请稍后再试')
        return false
      }
      const item=create({id:clip?.client_message_id || identifier(),at:Date.now(),content,
        state:'waiting',clip,duration:clip?.duration_ms,did:clip?.voice_draft_id,pending:Boolean(clip)})
      timing?.action(item,clip ? (clip.limit?'limit':'release') : 'text',clip?.releasedAt ?? pressedAt)
      if (!tracker.active()) paused=true
      if (clip) watchClip(item,clip)
      pump()
      scroll()
      return true
    }
    function leave(background) {
      const item=head(), user=owner
      if (!item || !item.clip || item.sent || paused || !navigator.onLine || background.account()!==user) {
        stop()
        return
      }
      const {id,clip,at}=item
      item.clip=null
      stop()
      const job=handoff={id,user,clip,cancel(){clip.discard?.(); if(handoff===job)handoff=null}}
      const active=()=>handoff===job && background.account()===user && navigator.onLine
      const update=(fields)=>{
        const saved=JSON.parse(sessionStorage.getItem(storageKey))
        if (!active() || saved?.owner!==user || saved.paused) return false
        const i=saved.items.find(i=>i.id===id)
        if (!i) return false
        Object.assign(i,fields)
        sessionStorage.setItem(storageKey,JSON.stringify(saved))
        return true
      }
      clip.onDraft=did=>{if(active())try{update({did})}catch(_){}}
      void (async()=>{
        const data=await clip.ready
        const did=clip.voice_draft_id
        if (!active() || !did || data?.draft_id!==did || !data.can_submit || data.state!=='ready' || Date.now()-at>=10000) return
        if (!update({did,state:'preparing'})) return
        const res=await background.prepare(submission(id)+'/prepare',{voice_draft_id:did})
        const start=Date.parse(res?.data?.prepared_at), until=Date.parse(res?.data?.window_until)
        if (!active() || res?.code!==0 || res.data?.request_id!==id || res.data?.operation!=='send' ||
            !(start<until && until>Date.now())) return
        // 先保存可核实身份。切回页面、丢失连接和切号都不能再次 POST。
        const sync=new ChatSubmissions.Reconciler({user:background.account,active:()=>false,unknown:()=>{}})
        sync.configure(tracker.timing)
        sync.restore(user)
        sync.start('send',id,{start,until})
        if (!update({did,state:'submitted',until})) return
        await background.post(id,did)
      })().catch(()=>{}).finally(()=>{if(handoff===job) job.cancel()})
    }
    function stop(logout=false) {
      dialog?.close()
      if (logout && owner) clearPrivate()
      for (const item of entries) {
        clearTimeout(item.timer)
        clearTimeout(item.expiry)
        item.clip?.discard?.()
      }
      owner=null
      entries=[]
      paused=false
      onSending?.(false)
    }
    function restore(account) {
      if (owner===account) return
      stop()
      owner=account
      if (!owner) return
      let saved
      try { saved=JSON.parse(sessionStorage.getItem(storageKey)) } catch (_) {}
      if (saved?.owner!==owner || !Array.isArray(saved?.items)) {clearPrivate();return}
      for (const i of saved.items) {
        if (typeof i?.id!=='string' || i.id.length>64 || !Object.hasOwn(labels,i.state)) continue
        const sent=['submitted','exhausted','abandoning'].includes(i.state)
        const record=tracker.records.get('send:'+i.id)
        if (sent && (record?.source_messages.length || record?.terminal)) continue
        if (!sent && !i.duration && !i.content && i.state!=='abandoned') continue
        const item=create({id:i.id,duration:i.duration,did:i.did,at:i.at,until:i.until,sent,
          state:i.state,content:sent?null:i.content,restored:true,abandoning:i.abandoning})
        if (!sent && handoff?.user===owner && handoff.id===i.id) {
          item.clip=handoff.clip
          handoff=null
          item.pending=true
          item.state='uploading'
          watchClip(item,item.clip)
          continue
        }
        if (sent) {
          if (!item.duration) item.row.dataset.awaitingContent='true'
          if (!record || record.exhausted || item.abandoning || Date.now()>=i.until) item.state='exhausted'
          if (!record) { item.detail=uncertain;item.abandoning=true }
          if (item.abandoning) void adjudicate(item,false)
        } else if (!['abandoned','rerecord','rejected'].includes(item.state)) {
          if (item.state!=='failed') item.state='waiting'
          paused=true
          if (item.duration) armExpiry(item)
        }
      }
      paused=paused || Boolean(saved.paused && entries.length) || head()?.state==='exhausted'
      render()
    }
    return {
      enqueue, restore, stop, leave,
      interrupt() {
        if (!owner) return
        for (const item of entries) {
          if (item.state==='preparing') {item.state='waiting';item.restored=true}
          if (item.state==='waiting' || item.state==='uploading') paused=true
        }
        render()
      },
      update(record,status) {
        if(record.operation!=='send') return
        const item=byId(record.request_id)
        if (!item?.sent || !valid(item)) return
        if (status.admission_state==='accepted') release(item)
        else if (record.exhausted || Date.now()>=item.until) exhaust(item)
      },
      unknown(record) {
        const item=byId(record.request_id)
        if (record.operation==='send' && item?.sent && record.exhausted) exhaust(item)
      },
      reject(id,detail,permanent) {
        const item=byId(id)
        if (item) failed(item,detail,permanent)
      }
    }
  }
  window.ChatSendQueue={mount,clearPrivate}
})()
