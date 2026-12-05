// Local Chrome acceptance only. Private tracks stay on 127.0.0.1.
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { browserSession } from './browser-session.mjs'
const b = await browserSession()
const folder = `E:/1HikingGIS/docs/unified-2026-11-17/screenshots/browser-script-${Date.now()}`
await mkdir(folder, { recursive: true })
const checks = []
const pause = () => new Promise(r => setTimeout(r, 400))
const record = (name, details) => { checks.push({ name, details }); console.log('PASS', name) }
const clickText = text => b.evaluate(`Array.from(document.querySelectorAll('button')).find(e=>e.textContent.trim()===${JSON.stringify(text)}).click()`)
const dimensions = async (width,height) => { await b.send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false}); await pause() }
async function details(route, size) {
  await b.evaluate("document.querySelector('.analysis-dock').scrollIntoView({block:'start'})")
  await pause()
  const data = await b.evaluate(`(() => {
    const rect=e=>{const r=e.getBoundingClientRect();return {left:r.left,top:r.top,right:r.right,bottom:r.bottom}};
    return {cards:[...document.querySelectorAll('.fixed-extrema-card')].map(e=>({text:e.innerText,rect:rect(e)})),chart:rect(document.querySelector('.analysis-chart')),markers:[...document.querySelectorAll('.extrema-marker')].map(rect),width:document.documentElement.clientWidth,scrollWidth:document.documentElement.scrollWidth,popovers:document.querySelectorAll('.extrema-tooltip').length};})()`)
  assert.equal(data.cards.length,2); assert.equal(data.popovers,0)
  for(const c of data.cards) assert.ok(c.rect.top>=data.chart.bottom)
  assert.ok(data.scrollWidth<=data.width)
  record(`${route} ${size} 固定双卡无图表遮挡`,data)
  await b.screenshot(`${folder}/${route}-${size}.png`)
  return data
}
try {
 await dimensions(1280,900)
 await b.send('Page.navigate',{url:'http://127.0.0.1:5173/'})
 await b.until("!!document.querySelector('.home-content')")
 await b.until("document.querySelector('.home-terrain')?.complete && document.querySelector('.home-terrain')?.naturalWidth > 0")
 await pause()
 await b.screenshot(`${folder}/home-desktop.png`)
 record('首页桌面',await b.evaluate("({text:document.querySelector('.home-content').innerText,canvasCount:document.querySelectorAll('.home-overview canvas').length,imageWidth:document.querySelector('.home-terrain').naturalWidth,imageHeight:document.querySelector('.home-terrain').naturalHeight})"))
 assert.equal(await b.evaluate("document.querySelectorAll('.home-overview canvas').length"),0)
 assert.equal(await b.evaluate("document.querySelectorAll('.home-workspace-grid > article').length"),5)
 await clickText('路线分析'); await clickText('首页概览')
 assert.equal(await b.evaluate("document.querySelectorAll('.home-overview canvas').length"),0)
 record('首页静态 Hero，无 Viewer 或共享 canvas')
 await dimensions(390,844); await b.screenshot(`${folder}/home-narrow.png`)
 assert.equal(await b.evaluate('document.documentElement.scrollWidth<=document.documentElement.clientWidth'),true)
 await dimensions(1280,900)
 for(const [name,file] of [['wugong','wugongshan-original.gpx'],['taishan','26430泰山红门↑东御道↓.gpx']]) {
  const {root}=await b.send('DOM.getDocument')
  const {nodeId}=await b.send('DOM.querySelector',{nodeId:root.nodeId,selector:'input[type=file]'})
  await b.send('DOM.setFileInputFiles',{nodeId,files:[`E:/1HikingGIS/data/raw/${file}`]})
  await b.until("!!document.querySelector('.fixed-extrema-card') && document.querySelector('.home-overview').style.display==='none'")
  assert.equal(await b.evaluate("new URL(location.href).searchParams.get('view')"),'route-analysis')
  assert.equal(await b.evaluate("document.querySelectorAll('.home-overview canvas,.home-flight-status').length"),0)
  record(`${name} 导入直接进入二维路线分析，无首页飞行阶段`)
  await pause(); await details(name,'desktop')
  const before=await b.evaluate("document.querySelector('.fixed-extrema-details').innerText")
  const marker=await b.evaluate("(()=>{const r=document.querySelector('.extrema-marker').getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()")
  await b.send('Input.dispatchMouseEvent',{type:'mouseMoved',...marker}); await pause()
  assert.equal(await b.evaluate("document.querySelector('.fixed-extrema-details').innerText"),before)
  record(`${name} 标记悬停不改变固定信息`)
  const chart=await b.evaluate("(()=>{const r=document.querySelector('.analysis-chart').getBoundingClientRect();return {x:r.left+r.width*.65,y:r.top+45}})()")
  await b.send('Input.dispatchMouseEvent',{type:'mouseMoved',...chart}); await pause()
  const tooltip=await b.evaluate("[...document.querySelectorAll('.analysis-chart div')].filter(e=>getComputedStyle(e).visibility==='visible' && e.innerText.includes('km') && e.style.position==='absolute').map(e=>e.innerText)")
  assert.ok(tooltip.length>0); record(`${name} 普通曲线 Tooltip`,tooltip)
  await b.screenshot(`${folder}/${name}-tooltip.png`)
  await dimensions(390,844); await details(name,'narrow')
  await dimensions(1280,900)
 }
 record('控制台异常',b.errors)
 assert.equal(b.errors.length,0)
} finally { await writeFile(`${folder}/browser-results.json`,JSON.stringify(checks,null,2)); b.close() }
