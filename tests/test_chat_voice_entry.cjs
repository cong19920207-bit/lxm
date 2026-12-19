const assert = require('node:assert/strict')
const {fixture} = require('./chat_voice_browser_support.cjs')

function mockPermission() {
  window.micRequests = 0
  Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {configurable:true,
    value:async()=>{window.micRequests++; throw new DOMException('denied','NotAllowedError')}})
}
async function main() {
  const {state,open,server}=await fixture()
  try {
    for (const entry of ['shell','standalone']) {
      const before=state.queries
      let view=await open(entry,{guest:true,initialize:mockPermission})
      assert.equal(state.queries,before)
      assert(await view.page.locator('.chat-voice-mode').isHidden())
      assert.equal(await view.page.evaluate(()=>window.micRequests),0)
      await view.context.close()
      state.cap.can_record=false
      view=await open(entry,{initialize:mockPermission})
      await view.page.waitForLoadState('networkidle')
      assert.ok(state.queries>before)
      assert(await view.page.locator('.chat-voice-mode').isHidden())
      const count=state.posts.length
      await view.page.locator('#msg-input').fill('用声音说晚安')
      await view.page.locator('#send-btn').click()
      await view.page.locator('[data-message-id="'+(count+1)*2+'"]').waitFor()
      assert.deepEqual(state.posts.at(-1).voice_capability,{version:1,can_play:true})
      assert.equal(await view.page.evaluate(()=>window.micRequests),0)
      await view.context.close()

      state.cap.can_record=true
      view=await open(entry,{initialize:()=>Object.defineProperty(navigator,'mediaDevices',{value:undefined})})
      await view.page.locator('.chat-voice-note').waitFor()
      assert.match(await view.page.locator('.chat-voice-note').innerText(),/不支持录音/)
      assert(await view.page.locator('#msg-input').isEditable())
      await view.context.close()
      const {page,context}=await open(entry,{initialize:mockPermission,width:340})
      const input=page.locator('#msg-input'), mode=page.locator('.chat-voice-mode')
      await mode.waitFor()
      await input.fill('这条请打字')
      await input.evaluate(el=>el.setSelectionRange(2,4))
      await mode.click()
      await page.getByRole('button',{name:'暂不使用'}).click()
      assert.deepEqual(await input.evaluate(el=>[el.selectionStart,el.selectionEnd]),[2,4])
      await mode.click()
      await page.locator('.chat-voice-hold').waitFor()
      assert(await input.isHidden())
      assert.equal(await mode.getAttribute('aria-label'),'切换为键盘输入')
      await page.keyboard.press('Escape')
      await page.locator('.chat-mic-notice').waitFor({state:'hidden'})
      assert.equal(await input.inputValue(),'这条请打字')
      assert.deepEqual(await input.evaluate(el=>[el.selectionStart,el.selectionEnd]),[2,4])
      assert.equal(await page.evaluate(()=>document.activeElement.id),'msg-input')
      assert.doesNotMatch(await page.locator('body').innerText(),/仅文字|优先语音|收听设置|手动恢复/)
      await page.locator('#send-btn').click()
      await page.locator('[data-message-id="'+(count+2)*2+'"]').waitFor()
      const request=state.posts.at(-1)
      const {visitor_reference, ...chat}=request
      if(visitor_reference!=null) assert.deepEqual(Object.keys(visitor_reference).sort(),['event_id','visitor_id'])
      assert.deepEqual(Object.keys(chat).sort(),['client_message_id','content','voice_capability'])
      assert.deepEqual(request.voice_capability,{version:1,can_play:true})
      assert.equal(await page.evaluate(()=>window.micRequests),0)
      assert.equal(state.drafts.length,0)
      assert(await page.evaluate(()=>document.querySelector('#send-btn').getBoundingClientRect().right<=innerWidth))
      await context.close()
      console.log(entry,'guest, closed input, unsupported device, draft and protocol passed')
    }
    assert.deepEqual(server.errors,[])
  } finally {await server.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
