/* 每个页面只持有一项聊天音频活动，通话占用始终优先。 */
(() => {
  'use strict'
  function mount({audio,current,stopPlayback,stopRecording}) {
    const rules=new AbortController()
    let active=null, occupied=false, serial=0
    const blocked=()=>rules.signal.aborted || document.hidden || occupied || window.VoiceEntry?.isAudioOccupied?.()
    function interrupt() {
      const item=active
      if (!item) return
      if (item.record) stopRecording()
      else stopPlayback()
      item.end()
    }
    function begin(record) {
      const user=current()
      if (!user || blocked() || (active && !record)) return false
      interrupt()
      const page=audio()
      const manager=record?page?.mediaActivities:page?.ducking
      const item={record}
      let lease, renew
      item.end=()=>{
        if (active!==item) return
        active=null
        clearTimeout(renew)
        void lease?.end({resumeAllowed:!blocked() && current()===user})
      }
      function register() {
        const prior=lease
        const id='chat-'+(record?'recording':'play')+'-'+(++serial)
        lease=manager.begin(id,{
          kind:record?'recording':'short', timeoutMs:60000, resumeAllowed:true,
          stop(){
            // The service can expire the lease independently, e.g. during navigation.
            if (active===item && lease?.id===id) {
              lease=null
              interrupt()
            }
            return true
          }
        })
        void prior?.end()
        if (!lease) return false
        if (!record) renew=setTimeout(()=>{
          if (active===item && (blocked() || !register())) interrupt()
        },50000)
        return true
      }
      if (page && (!manager || !register())) return false
      active=item
      return item.end
    }
    window.addEventListener('voice:audio-occupancy',event=>{
      occupied=Boolean(event.detail?.occupied)
      if (occupied) interrupt()
    },{signal:rules.signal})
    window.addEventListener('pagehide',interrupt,{signal:rules.signal})
    document.addEventListener('visibilitychange',()=>{if (document.hidden) interrupt()},{signal:rules.signal})
    return {record:()=>begin(true),play:()=>begin(false),interrupt,destroy(){rules.abort();interrupt()}}
  }
  window.ChatVoiceActivity={mount}
})()
