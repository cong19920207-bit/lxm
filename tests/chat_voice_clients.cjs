// 仅由 test_chat_voice_clients.py 启动。一个请求一行，按序与隔离 ASGI 应用交换。
const assert=require('node:assert/strict')
const {fixture}=require('./chat_voice_browser_support.cjs')
const input=require('node:readline').createInterface({input:process.stdin})
const replies=input[Symbol.asyncIterator]()
let queue=Promise.resolve()
async function intercept(req,res,url){
  if (!url.pathname.startsWith('/api/chat/') || url.pathname.startsWith('/api/chat/voice/')) return false
  let body=''
  for await(const chunk of req) body+=chunk
  queue=queue.then(async()=>{
    process.stdout.write(JSON.stringify({method:req.method,url:url.pathname+url.search,body,
      idempotencyKey:req.headers['idempotency-key']})+'\n')
    const line=await replies.next()
    if (line.done) return res.writeHead(503).end()
    const result=JSON.parse(line.value)
    res.writeHead(200,{'Content-Type':result.type}).end(result.body)
  })
  await queue
  return true
}
async function run(){
  const shared=await fixture({intercept})
  try {
    const sender=process.argv[2]
    const first=await shared.open(sender),second=await shared.open(sender==='shell'?'standalone':'shell')
    const row=(client,n)=>client.page.locator('.msg-row.user').nth(n)
    const action=(client,n)=>row(client,n).locator('.voice-failure button')
    for (const c of [first,second]) await action(c,0).waitFor()
    await first.page.locator('#msg-input').fill('第二组的请求')
    await first.page.locator('#send-btn').click()
    await action(first,1).waitFor()
    assert.equal(await action(first,0).isVisible(),false)
    await action(second,0).click()
    await row(second,0).locator('.msg-bang').waitFor({state:'detached'})
    assert.equal(await action(second,0).isVisible(),false)
    for(let n=0;n<2;n++){
      await first.page.waitForTimeout(325)
      const target=row(first,1).locator('.msg-bang')
      const prior=await target.getAttribute('data-group-version')
      await (n ? target : action(first,1)).click()
      if (!n) await first.page.waitForFunction(old=>{
        const b=document.querySelectorAll('.msg-row.user')[1]?.querySelector('.msg-bang')
        return b && b.dataset.groupVersion!==old
      },prior)
      else await row(first,1).getByText(/本组重试次数已用完/).waitFor()
    }
    assert.equal(await first.page.locator('.msg-bang').count(),0)
    assert.equal(await first.page.locator('.msg-row.user').count(),2)
    assert.deepEqual([...first.dialogs,...second.dialogs,...shared.server.errors],[])
    await queue
  } finally {await shared.server.close();input.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
