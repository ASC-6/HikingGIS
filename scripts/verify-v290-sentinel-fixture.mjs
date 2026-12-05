// Browser acceptance of the synthetic Sentinel workflow; uses 5198/8030, with no live provider.
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { browserSession } from './browser-session.mjs'

const b = await browserSession(Number(process.env.HIKINGGIS_BROWSER_PORT || 9226), true)
const v291 = process.argv.includes('--v291')
const directory = resolve(process.env.HIKINGGIS_EVIDENCE_DIR || (v291 ? 'docs/v2.9.1/screenshots' : 'docs/v2.9.0/screenshots'))
const checks = []
const read = text => b.until(`document.querySelector('.gis-workbench')?.innerText.includes(${JSON.stringify(text)})`, 40000)
const press = (text, scope = '.gis-workbench') => b.evaluate(`
  (() => {
    const button = [...document.querySelectorAll(${JSON.stringify(scope + ' button')})]
      .find(el => el.textContent.trim() === ${JSON.stringify(text)} && el.getClientRects().length);
    if (!button || button.disabled) throw Error('Control unavailable: ' + ${JSON.stringify(text)});
    button.click()
  })()`)
const update = (selector, value) => b.evaluate(`(() => {
  const el = document.querySelector(${JSON.stringify(selector)})
  el.value = ${JSON.stringify(value)}
  el.dispatchEvent(new Event('input', { bubbles: true }))
})()`)
const evidence = async (name, file) => {
  console.log('PASS', name)
  checks.push(name)
  await b.screenshot(resolve(directory, file))
}
try {
  await b.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false })
  await b.send('Storage.clearDataForOrigin', { origin: 'http://127.0.0.1:5198', storageTypes: 'local_storage' })
  await b.send('Page.navigate', { url: 'http://127.0.0.1:5198/' })
  await b.until("!!document.querySelector('.top-nav')")
  await b.upload(resolve(`backend/storage/${v291 ? 'v291' : 'v290'}-browser-fixture/synthetic.gpx`), "!!document.querySelector('.clear-current-route:not([disabled])')")
  await press('遥感数据', '.top-nav')
  await b.evaluate("(() => { const scope = document.querySelector('select:has(option[value=route])'); if (scope) { scope.value = 'route'; scope.dispatchEvent(new Event('change', { bubbles: true })); } })()")
  await read('合成测试路线')
  await update('input[min="100"]', '120')
  await press('生成 AOI')
  await read('检索缓冲区')
  await update('.sentinel-fields label:nth-child(1) input', '2025-01-01')
  await update('.sentinel-fields label:nth-child(2) input', '2025-01-31')
  await b.click('.sentinel-form input[type=checkbox]')
  await press('授权并检索')
  await read('产品结果与选择（2）')
  await press('查看足迹与详情')
  await press('读取官方快览')
  await b.until("!!document.querySelector('.sentinel-result img')?.naturalWidth")
  await b.evaluate("document.querySelectorAll('.sentinel-result input[type=checkbox]')[0].click()")
  await read('已选 1 景')
  await b.evaluate("document.querySelectorAll('.sentinel-result input[type=checkbox]')[1].click()")
  await read('联合足迹覆盖 100.0%')
  if (v291) {
    await read('下载范围与本机占用')
    await read('00000000-0000-0000-0000-000000000011 · Sentinel-2 L2A')
  }
  await evidence('检索、官方格式快览和多景联合覆盖（模拟服务）', 'fixture-selection.png')
  if (await b.evaluate("!!document.querySelector('select:has(option[value=route])')")) {
    const option = index => `document.querySelectorAll('.sentinel-result input[type=checkbox]')[${index}]`
    const consent = "[...document.querySelectorAll('label')].find(el => el.textContent.includes('我确认下载上述单景'))?.querySelector('input')"
    await b.evaluate(`${option(1)}.click()`)
    for (let index = 0; index < 2; index++) {
      await b.until(`${consent} && !${consent}.disabled`)
      await b.evaluate(`${consent}.click()`)
      await press('确认下载所选影像')
      await b.until(`document.querySelector('.gis-workbench').innerText.split('下载并验证完成').length >= ${index + 2}`, 40000)
      if (index === 0) await b.evaluate(`${option(0)}.click(); ${option(1)}.click()`)
    }
    await b.evaluate(`${option(0)}.click()`)
    await read('处理所选已验证影像')
  } else {
    await press('确认下载所选影像')
    await read('下载并验证完成')
  }
  await evidence('SAFE ZIP 下载和校验（模拟传输）', 'fixture-verified.png')
  await press(await b.evaluate("document.querySelector('.gis-workbench').innerText.includes('处理所选已验证影像')")
    ? '处理所选已验证影像' : '生成路线真彩色')
  await read('真彩色产品可用')
  await press('地图预览')
  await b.until("!!document.querySelector('image[data-layer=sentinel]')")
  await evidence('真彩色处理、清单与地图预览', 'fixture-local-library.png')
  await press('在三维显示')
  await read('影像按地理范围叠加在椭球上')
  await b.until("document.querySelectorAll('.scene-viewer canvas').length === 1")
  // Cesium advertises the layer as soon as it starts the animated camera flight.
  await new Promise(resolveFrame => setTimeout(resolveFrame, 1600))
  await evidence('关联影像在三维场景重用', 'fixture-new-sentinel-scene.png')
  await press('遥感数据', '.top-nav')
  await read('真彩色产品可用')
  await press('三维场景', '.top-nav')
  await read('影像按地理范围叠加在椭球上')
  assert.deepEqual(b.errors, [])
  checks.push('跨页任务与影像状态恢复')
} catch (error) {
  checks.push({ failure: String(error) })
  await b.screenshot(resolve(directory, 'fixture-browser-failure.png'))
  throw error
} finally {
  await writeFile(resolve(directory, 'batch-c-browser-fixture.json'), JSON.stringify(checks, null, 2))
  b.close()
}
