// H5 在首次发包前取得服务端核实窗。旧文字回归仍通过原接口模拟送达及断线。
module.exports = (req,res,url,now=Date.now()) => {
  const match=/^\/api\/chat\/submissions\/send\/b64\.([\w-]+)\/prepare$/.exec(url.pathname)
  if (req.method!=='POST' || !match) return false
  const data={operation:'send',request_id:Buffer.from(match[1],'base64url').toString('utf8'),
    prepared_at:new Date(now).toISOString(),window_until:new Date(now+240000).toISOString(),
    expires_at:new Date(now+604800000).toISOString()}
  res.writeHead(200,{'Content-Type':'application/json'})
  res.end(JSON.stringify({code:0,data}))
  return true
}
