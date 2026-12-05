// Capture actual Chromium rendering against the isolated V2.11 fixture.
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { browserSession } from './browser-session.mjs'

const directory = resolve(process.env.HIKINGGIS_V211_SCREENSHOTS || 'docs/v2.11.0/screenshots')
const wugongshan = process.env.HIKINGGIS_V212_FIXTURE === '1'
const api = 'http://127.0.0.1:8029'
const ui = 'http://127.0.0.1:5199/'
const b = await browserSession(Number(process.env.HIKINGGIS_BROWSER_PORT || 9226), true)
const checks = []
const workbench = '.gis-workbench'
const read = text => b.until(`document.querySelector(${JSON.stringify(workbench)})?.innerText.includes(${JSON.stringify(text)})`, 40000)
const button = (name, scope = workbench) => `Array.from(document.querySelectorAll(${JSON.stringify(scope + ' button')})).find(el => el.textContent.trim() === ${JSON.stringify(name)} && el.getClientRects().length)`
async function press(name, scope) {
  await b.until(`(() => { const el = ${button(name, scope)}; return el && !el.disabled })()`)
  await b.evaluate(`${button(name, scope)}.click()`)
}
async function show(fragment) {
  await b.evaluate(`(() => {
    const el = [...document.querySelectorAll('summary')].find(e => e.textContent.includes(${JSON.stringify(fragment)}));
    if (!el) throw new Error('Panel missing');
    el.parentElement.open = true;
    el.scrollIntoView({ block: 'start' });
  })()`)
}
async function capture(file, label) {
  await b.screenshot(resolve(directory, file))
  checks.push({ file, label })
  console.log('PASS', file, label)
}
async function input(selector, value) {
  await b.evaluate(`(() => {
    const input = document.querySelector(${JSON.stringify(selector)});
    input.value = ${JSON.stringify(value)};
    input.dispatchEvent(new Event('input', { bubbles: true }));
  })()`)
}
try {
  await b.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false })
  await b.send('Storage.clearDataForOrigin', { origin: ui.slice(0, -1), storageTypes: 'local_storage' })
  await b.send('Page.navigate', { url: `${ui}?view=${encodeURIComponent('遥感数据')}` })
  await read('未配置')
  if (wugongshan) {
    await b.upload(resolve('data/raw/wugongshan-original.gpx'), "!!document.querySelector('.clear-current-route:not([disabled])')")
    await press('遥感数据', '.top-nav')
    await read('武功山公开研究区')
  } else {
    await b.evaluate("(() => { const select = document.querySelector('select:has(option[value=public])'); if (select) { select.value = 'public'; select.dispatchEvent(new Event('change', { bubbles: true })); } })()")
  }
  await show('CDSE 认证与续期')
  await capture('wp13-auth-unconfigured.png', '默认公开范围，本机认证未配置')
  assert.equal((await fetch(`${api}/__fixture__/configure`, { method: 'POST' })).status, 200)
  await read('未认证')
  await press('测试 CDSE 连接')
  await read('正在刷新')
  await capture('wp13-auth-refresh.png', '浏览器显示真实刷新状态，身份传输隔离模拟')
  await read('最近成功')
  await capture('wp13-authenticated.png', 'DPAPI 导入、模拟身份服务和成功时间')
  await press('生成 AOI')
  await read('查看将发送的范围')
  if (wugongshan) {
    await press('核对本次查询')
    await read('仅目录元数据')
    await capture('g1-public-query-plan.png', '公开武功山待发参数与本机演示范围，隔离服务')
    await b.evaluate("[...document.querySelectorAll('label')].find(el => el.textContent.includes('同意本次将上述包围盒')).querySelector('input').click()")
  } else {
    await input('.sentinel-fields label:nth-child(1) input', '2025-01-01')
    await input('.sentinel-fields label:nth-child(2) input', '2025-01-31')
    await b.until("!!document.querySelector('.sentinel-form input[type=checkbox]:not([disabled])')")
    await b.click('.sentinel-form input[type=checkbox]')
  }
  await press('授权并检索')
  await read('产品结果与选择（1）')
  await press('查看足迹与详情')
  if (wugongshan) await read('本次仅授权目录')
  else {
    await press('读取官方快览')
    await b.until("!!document.querySelector('.sentinel-result img')?.naturalWidth")
  }
  await show('产品结果与选择')
  await capture('wp13-catalogue.png', wugongshan ? '隔离目录、两种足迹覆盖，无快览' : '模拟目录、足迹和快览，公开 AOI')
  await b.click('.sentinel-result input[type=checkbox]')
  await read('我确认下载上述单景')
  assert.deepEqual(await (await fetch(`${api}/api/sentinel/jobs`)).json(), [])
  assert.equal(await b.evaluate(`${button('确认下载所选影像')}.disabled`), true)
  await show('下载范围与本机占用')
  await capture('wp13-download-confirmation.png', 'UUID、空间预算和独立确认，确认前无下载任务')
  await b.evaluate("[...document.querySelectorAll('label')].find(el => el.textContent.includes('我确认下载上述单景')).querySelector('input').click()")
  await press('确认下载所选影像')
  await read('正在下载原始 SAFE ZIP')
  await show('下载与处理任务')
  await capture('wp13-downloading.png', '模拟文件传输，真实任务 UI 显示下载和取消')
  await read('下载并验证完成')
  await capture('wp13-safe-verified.png', 'SAFE 校验、任务完成和派生入口')
  await press('生成路线真彩色')
  await read('真彩色产品可用')
  await press('地图预览')
  await b.until("!!document.querySelector('image[data-layer=sentinel]')")
  await show('本地影像库')
  await capture('wp13-library-rgb.png', '裁剪真彩色及本机目录，源为合成 SAFE')
  await press('在三维显示')
  await read(wugongshan ? '影像贴覆在当前 DEM 网格上' : '影像按地理范围叠加在椭球上')
  await b.until("document.querySelectorAll('.scene-viewer canvas').length === 1")
  await new Promise(frame => setTimeout(frame, 1300))
  await capture('wp13-scene.png', wugongshan ? '合成卫星影像贴覆武功山既有真实整网格' : 'Cesium 加载公开范围影像，不依赖 GPX 或 DEM')
  const opacity = '.gis-workbench input[aria-label="影像透明度"]'
  const range = await b.evaluate(`document.querySelector(${JSON.stringify(opacity)}) ? ${JSON.stringify(opacity)} : '.gis-workbench input[type=range]'`)
  await input(range, '.35')
  await b.until(`document.querySelector(${JSON.stringify(range)})?.value === '0.35'`)
  const visibility = "[...document.querySelectorAll('label')].find(el => el.textContent.includes('显示本地影像')).querySelector('input')"
  await b.evaluate(`${visibility}.click()`)
  await b.until(`!${visibility}.checked`)
  await capture('wp13-scene-controls.png', '三维影像透明度与显隐控制')
  assert.deepEqual(b.errors, [])
  for (const [name, title] of wugongshan ? [] : [['ERD', '正式 GeoPackage'], ['DFD-context', '系统上下文'], ['DFD-level-1', '一级数据流'],
    ['DFD-level-2', '遥感处理二级'], ['state-auth', 'CDSE 认证'], ['state-download', '下载与处理状态转换']]) {
    const source = pathToFileURL(resolve(`docs/design/diagrams/${name}.svg`)).href
    await b.send('Page.navigate', { url: source })
    await b.until(`document.querySelector('svg title')?.textContent.includes(${JSON.stringify(title)})`)
    await b.send('Emulation.setDeviceMetricsOverride', { width: 1200, height: 850, deviceScaleFactor: 1, mobile: false })
    await capture(`wp14-${name}.png`, `Chrome 渲染 ${name} 源图`)
  }
} catch (error) {
  checks.push({ failure: String(error) })
  await b.screenshot(resolve(directory, 'wp13-browser-failure.png'))
  throw error
} finally {
  await writeFile(resolve(directory, 'wp13-browser-checks.json'), JSON.stringify(checks, null, 2))
  b.close()
}
