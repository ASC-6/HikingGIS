// Local-only acceptance. Launch the current application on 5199/8029 and Chrome CDP on 9226.
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { browserSession } from './browser-session.mjs'
import { fullscreenMatrix, injectContextLoss, instrumentPC, mouseMatrix, resources } from './v291-pc-observations.mjs'

const pcOnly = process.argv.includes('--pc-only')
const desktopSizes = process.env.HIKINGGIS_V212_FIXTURE === '1'
  ? [[1920, 1080], [1600, 900], [1366, 768], [1024, 768]]
  : [[1920, 1080], [1440, 900], [1280, 800], [1024, 768]]
const dir = resolve(process.env.HIKINGGIS_EVIDENCE_DIR || (pcOnly ? 'docs/v2.9.1/screenshots' : 'docs/v2.9.0/screenshots'))
const b = await browserSession(Number(process.env.HIKINGGIS_BROWSER_PORT || 9226), true)
const checks = []
const resourceSamples = []
const report = (name, evidence) => { checks.push({ name, evidence }); console.log('PASS', name) }
const clickText = (text, within = 'main.gis-workbench') => b.evaluate(`
  (() => {
    const button = [...document.querySelectorAll(${JSON.stringify(within + ' button')})]
      .find(el => el.textContent.trim() === ${JSON.stringify(text)} && el.getClientRects().length);
    if (!button || button.disabled) throw Error('Button missing or disabled: ' + ${JSON.stringify(text)});
    button.click()
  })()`)
const waitText = text => b.until(`document.querySelector('.gis-workbench')?.innerText.includes(${JSON.stringify(text)})`, 45000)
const routeScope = () => b.evaluate(`(() => {
  const scope = document.querySelector('select:has(option[value=route])');
  if (!scope) return false;
  scope.value = 'route'; scope.dispatchEvent(new Event('change', { bubbles: true })); return true;
})()`)
const viewport = (width, height) => b.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false })
const nav = async tab => {
  await clickText(tab, '.top-nav')
  await b.until(`document.querySelector('.gis-map-title h2')?.textContent.trim() === ${JSON.stringify(tab)}`)
}
const size = () => b.evaluate(`(() => {
  const width = document.documentElement.clientWidth
  const map = document.querySelector('.gis-map').getBoundingClientRect()
  const tools = document.querySelector('.gis-tools').getBoundingClientRect()
  const side = document.querySelector('.gis-sidebar')
  return { width, scroll: document.documentElement.scrollWidth, map: Math.round(map.width),
           mapHeight: Math.round(map.height), toolsInside: tools.right <= width, sidebar: side.getClientRects().length > 0 }
})()`)
const layout = async (name, width, height) => {
  await viewport(width, height)
  const dims = await size()
  assert.ok(dims.scroll <= dims.width, JSON.stringify(dims))
  assert.ok(dims.map >= 320 && dims.mapHeight >= 370 && dims.toolsInside, JSON.stringify(dims))
  report(`${name} ${width}x${height}`, dims)
}
const toggleSide = () => b.click('.gis-tools [aria-expanded]')
const field = value => b.evaluate(`(() => {
  const select = document.querySelector('.layer-controls select')
  select.value = ${JSON.stringify(value)}
  select.dispatchEvent(new Event('change', { bubbles: true }))
})()`)

try {
  await viewport(1440, 900)
  if (pcOnly) await instrumentPC(b)
  await b.send('Storage.clearDataForOrigin', { origin: 'http://127.0.0.1:5199', storageTypes: 'local_storage' })
  await b.send('Page.navigate', { url: 'http://127.0.0.1:5199/?view=%E9%81%A5%E6%84%9F%E6%95%B0%E6%8D%AE' })
  await b.until("!!document.querySelector('.gis-workbench')")
  if (await routeScope()) { await waitText('导入 GPX'); await waitText('未配置') }
  else { await waitText('导入 GPX 后'); await waitText('下载数据源未配置') }
  await b.screenshot(resolve(dir, 'remote-empty.png'))
  report('遥感空态与未配置状态')

  for (const [label, file] of [
    ['武功山', 'wugongshan-original.gpx'], ['泰山', '26430泰山红门↑东御道↓.gpx'],
    ['黄山', '25714黄山云谷寺↑慈光阁↓.gpx'], ['老君山', '老君山.gpx'],
  ]) {
    await b.upload(resolve('data/raw', file), "!!document.querySelector('.clear-current-route:not([disabled])')")
    await nav('遥感数据')
    await routeScope()
    await b.until("Array.from(document.querySelectorAll('.gis-sidebar button')).some(b => b.textContent.trim() === '生成 AOI' && !b.disabled)")
    await clickText('生成 AOI')
    await waitText('检索缓冲区')
    const text = await b.evaluate("document.querySelector('.gis-sidebar').innerText")
    assert.ok(text.includes('授权并检索'))
    assert.equal(await b.evaluate("Array.from(document.querySelectorAll('.gis-sidebar button')).find(b=>b.textContent.trim()==='授权并检索').disabled"), true)
    assert.ok(await b.evaluate("document.querySelector('.landscape-map path[fill=\"#286b59\"]')?.getAttribute('d')?.length > 20"))
    report(`${label} GPX / 本机 AOI / 授权前无法检索`)
    if (label === '武功山') {
      await b.screenshot(resolve(dir, 'remote-aoi.png'))
      for (const [w, h] of desktopSizes) await layout('遥感', w, h)
      const before = await size()
      await toggleSide()
      assert.ok((await size()).map > before.map)
      await toggleSide()
      await clickText('全屏')
      await b.until("document.fullscreenElement || document.querySelector('.css-fullscreen')")
      await clickText('退出全屏')
      await b.until("!document.fullscreenElement && !document.querySelector('.css-fullscreen')")
      report('遥感折叠与全屏退出')
      if (pcOnly) {
        await mouseMatrix(b, '遥感', clickText, report)
        await fullscreenMatrix(b, '遥感', clickText, report)
      }
    }
    await nav('三维场景')
    await b.until("document.querySelectorAll('.scene-viewer canvas').length === 1", 45000)
    if (label !== '武功山') {
      await waitText('当前路线无匹配的本地 DEM')
      assert.equal(await b.evaluate("document.querySelectorAll('.gis-sidebar fieldset').length"), 0)
      report(`${label} 三维无 DEM 回退`)
      continue
    }
    await waitText('已加载真实 DEM')
    await waitText('缺失 0 点')
    await new Promise(resolveFrame => setTimeout(resolveFrame, 900))
    await b.screenshot(resolve(dir, 'scene-dem.png'))
    await clickText('加载本地 Sentinel-2 影像')
    await waitText('影像贴覆在当前 DEM')
    await b.screenshot(resolve(dir, 'scene-legacy-sentinel.png'))
    await clickText('显示 TIN 线框')
    await waitText('关闭 TIN 线框')
    await clickText('关闭 TIN 线框')
    await clickText('定位路线最高点')
    await waitText('已定位观察点')
    await clickText('定位路线最低点')
    await waitText('已定位观察点')
    await clickText('复位视角')
    for (const [w, h] of desktopSizes) await layout('三维', w, h)
    if (pcOnly) {
      const before = await resources(b, '初次加载旧 Sentinel-2', resourceSamples)
      assert.equal(before.connected, 1)
      for (let i = 0; i < 3; i++) {
        await clickText('加载本地 Sentinel-2 影像')
        await waitText('影像贴覆在当前 DEM')
      }
      await mouseMatrix(b, '三维', clickText, report)
      await fullscreenMatrix(b, '三维', clickText, report)
    }
    const before = await size()
    await toggleSide()
    assert.ok((await size()).map > before.map)
    await b.screenshot(resolve(dir, 'scene-panel-collapsed.png'))
    await toggleSide()
    if (pcOnly) {
      const during = await resources(b, '影像替换三次、折叠和展开', resourceSamples)
      assert.equal(during.connected, 1)
      assert.equal(during.everCreated, 1)
    }
    report('武功山 DEM / 贴地 / TIN / Sentinel-2 / 定位 / 折叠')
    await nav('景观分析')
    assert.equal(await b.evaluate("document.querySelectorAll('.scene-viewer canvas').length"), 0)
    await b.until("!!document.querySelector('image[data-layer=slope_deg]')", 45000)
    for (const mode of ['slope_deg', 'aspect_deg', 'hillshade', 'relief_m']) {
      await b.until("!!document.querySelector('image[data-layer=slope_deg]')")
      await field(mode)
      await b.until(`!!document.querySelector('image[data-layer=${mode}]')`)
      report(`景观图层 ${mode}`)
      await field('slope_deg')
    }
    await b.until("[...document.querySelectorAll('.gis-sidebar button')].some(el => el.textContent.trim() === '显示路线附近土地覆盖' && !el.disabled)")
    await clickText('显示路线附近土地覆盖')
    await b.until("!!document.querySelector('image[data-layer=worldcover]')", 45000)
    await clickText('采用路线 GPS 最高点位置')
    await clickText('计算视域')
    await b.until("!!document.querySelector('image[data-layer=viewshed]')", 45000)
    await b.evaluate(`(() => {
      const slider = document.querySelector('.layer-controls input[type=range]')
      slider.value = '.55'; slider.dispatchEvent(new Event('input', { bubbles: true }))
    })()`)
    await b.until("document.querySelector('image[data-layer=viewshed]')?.getAttribute('opacity') === '0.55'")
    await b.click('.layer-controls input[type=checkbox]')
    await b.until("!document.querySelector('image[data-layer=viewshed]')")
    await b.click('.layer-controls input[type=checkbox]')
    await b.until("document.querySelector('image[data-layer=viewshed]')?.getAttribute('opacity') === '0.55'")
    await clickText('计算走廊组成')
    await waitText('土地覆盖面积估计')
    await b.screenshot(resolve(dir, 'landscape-corridor.png'))
    for (const [w, h] of desktopSizes) await layout('景观', w, h)
    const expanded = await size()
    await toggleSide()
    assert.ok((await size()).map > expanded.map)
    await b.screenshot(resolve(dir, 'landscape-panel-collapsed.png'))
    report('景观七类图层 / 走廊统计 / 折叠，离场后的 Viewer 已销毁')

    if (pcOnly) {
      await toggleSide()
      await mouseMatrix(b, '景观', clickText, report)
      await fullscreenMatrix(b, '景观', clickText, report)
      const exited = await resources(b, '首个 Viewer 离场', resourceSamples)
      assert.equal(exited.connected, 0)
      assert.equal(exited.detachedActive, 0)
    }
    for (const [w, h] of pcOnly ? [] : [[390, 844], [375, 812]]) {
      for (const page of ['遥感数据', '三维场景', '景观分析']) {
        await viewport(w, h)
        await nav(page)
        await layout(page, w, h)
        assert.equal((await size()).sidebar, false)
        await toggleSide()
        const opened = await size()
        assert.ok(opened.sidebar && opened.scroll <= opened.width)
        if (page === '三维场景') {
          await waitText('已加载真实 DEM')
          await new Promise(resolveFrame => setTimeout(resolveFrame, 900))
        }
        if (page === '景观分析') await b.until("!!document.querySelector('image[data-layer=slope_deg]')")
        await b.screenshot(resolve(dir, `narrow-${w}-${page}.png`))
        await b.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape' })
        assert.equal((await size()).sidebar, false)
      }
    }
    await viewport(1440, 900)
  }
  if (pcOnly) {
    for (let cycle = 1; cycle <= 3; cycle++) {
      await nav('景观分析')
      assert.equal((await resources(b, `离场 ${cycle}`, resourceSamples)).connected, 0)
      await nav('三维场景')
      await waitText('当前路线无匹配的本地 DEM')
      assert.equal((await resources(b, `重新进入 ${cycle}`, resourceSamples)).connected, 1)
    }
    report('Viewer 创建、销毁和重进', resourceSamples.map(({ label, canvases, connected }) => ({label, canvases, connected})))
    report('浏览器模拟 WebGL context loss', await injectContextLoss(b))
    await b.screenshot(resolve(dir, 'simulated-context-loss.png'))
    await nav('景观分析')
    assert.equal((await resources(b, '故障后离场', resourceSamples)).connected, 0)
    await nav('三维场景')
    await waitText('当前路线无匹配的本地 DEM')
    assert.equal((await resources(b, '故障后重进', resourceSamples)).connected, 1)
  }
  assert.deepEqual(b.errors, [])
  report('运行时未捕获异常', 0)
} catch (error) {
  checks.push({ failure: String(error) })
  await b.screenshot(resolve(dir, 'browser-failure.png'))
  throw error
} finally {
  await writeFile(resolve(dir, pcOnly ? 'pc-matrix.json' : 'batch-e-browser.json'), JSON.stringify(checks, null, 2))
  if (pcOnly) await writeFile(resolve(dir, 'pc-resources.json'), JSON.stringify(resourceSamples, null, 2))
  b.close()
}
