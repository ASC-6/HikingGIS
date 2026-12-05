// Real Chrome and backend. No item search, private route import or asset reads.
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { browserSession } from './browser-session.mjs'

const directory = resolve(process.env.HIKINGGIS_EVIDENCE_DIR)
const browser = await browserSession(Number(process.env.HIKINGGIS_BROWSER_PORT || 9226), true)
const panel = "document.querySelector('.earth-search-panel')"
const button = name => `[...${panel}.querySelectorAll('button')].find(el => el.textContent.trim() === ${JSON.stringify(name)})`
const results = { captures: [], viewports: [] }

async function viewport(width, height) {
  await browser.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false })
}

async function capture(file, selector, block = 'start') {
  if (selector) await browser.evaluate(`${selector}.scrollIntoView({ block: '${block}' })`)
  await browser.evaluate('document.fonts.ready.then(() => true)')
  await browser.screenshot(resolve(directory, file))
  results.captures.push(file)
  console.log('PASS', file)
}

try {
  await viewport(1600, 900)
  const local = await browser.send('Page.navigate', { url: `http://127.0.0.1:5199/?view=${encodeURIComponent('遥感数据')}` })
  assert.equal(local.errorText, undefined, local.errorText)
  await browser.until(`${panel}?.innerText.includes('无需账号或 Token')`, 30000)
  assert.equal(await browser.evaluate(`${panel}.querySelectorAll('input[type=password]').length`), 0)
  await capture('g2-provider-anonymous.png', panel)

  await browser.evaluate(`${button('检查公开 Collection')}.click()`)
  await browser.until(`${panel}.innerText.includes('已读取 Collection 元数据')`, 36000)
  await browser.evaluate(`${panel}.querySelector('details').open = true`)
  await capture('g2-stac-collection.png', panel)

  await browser.evaluate(`${button('本机核对范围与日期')}.click()`)
  await browser.until(`${panel}.innerText.includes('114.16 / 27.41 / 114.29 / 27.59')`)
  assert.equal(await browser.evaluate(`${panel}.querySelectorAll('input[type=checkbox]:not(:checked)').length`), 2)
  const searchButton = button('确认并查询 Earth Search')
  assert.equal(await browser.evaluate(`${searchButton}.disabled`), true)
  await browser.evaluate(`${panel}.querySelector('input[type=checkbox]').click()`)
  assert.equal(await browser.evaluate(`${searchButton}.disabled`), true)
  await browser.evaluate(`${panel}.querySelector('input[type=checkbox]').click()`)

  for (const [width, height] of [[1920, 1080], [1600, 900], [1366, 768], [1024, 768]]) {
    await viewport(width, height)
    const dimensions = await browser.evaluate(`({ width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth,
      fitsPanel: ${panel}.getBoundingClientRect().right <= innerWidth })`)
    assert.deepEqual(dimensions, { width, height, scrollWidth: width, fitsPanel: true })
    results.viewports.push(dimensions)
    await capture(`g3-local-approval-${width}x${height}.png`, searchButton, 'center')
  }

  const requests = await browser.evaluate(`performance.getEntriesByType('resource').map(e => new URL(e.name).pathname)`)
  assert.ok(!requests.includes('/api/sentinel/earth-search/search'))
  results.localPlanNotSent = true
  results.localUncaughtErrors = browser.errors.length
  assert.equal(results.localUncaughtErrors, 0)

  await viewport(1600, 900)
  const research = await browser.send('Page.navigate', { url: 'https://www.gscloud.cn/sources/index?pid=446&ptitle=Sentinel%E6%95%B0%E6%8D%AE&rootid=1' })
  assert.equal(research.errorText, undefined, research.errorText)
  await browser.until("location.hostname === 'www.gscloud.cn' && document.body?.innerText.includes('Sentinel-2')", 35000)
  await capture('g1-gscloud-directory.png', 'document.body')

  const homepage = await browser.send('Page.navigate', { url: 'https://www.gscloud.cn/' })
  assert.equal(homepage.errorText, undefined, homepage.errorText)
  await browser.until("location.hostname === 'www.gscloud.cn' && document.body?.innerText.includes('登录')", 35000)
  await capture('g1-gscloud-login.png', 'document.body')
  results.gscloudAnonymousResearch = true
} catch (error) {
  results.failure = String(error)
  throw error
} finally {
  await writeFile(resolve(directory, 'browser-checks.json'), JSON.stringify(results, null, 2))
  browser.close()
}
