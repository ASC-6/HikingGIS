// Run only for the separately authorized G3 directory query. Chrome connects to loopback.
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { browserSession } from './browser-session.mjs'

const directory = resolve(process.env.HIKINGGIS_EVIDENCE_DIR)
const port = Number(process.env.HIKINGGIS_BROWSER_PORT || 9226)
const browser = await browserSession(port, true)
const api = '/api/sentinel/earth-search'
const panel = "document.querySelector('.earth-search-panel')"
const list = "document.querySelector('.earth-search-results')"
const navigation = 'http://127.0.0.1:5199/'
const check = { captured: [], sizes: [], browser: await browser.send('Browser.getVersion') }
const network = new Map()
const finished = new Set()
const savedResponse = process.env.HIKINGGIS_G3_SAVED_RESPONSE
const prefix = savedResponse ? 'g3-replay' : 'g3-live'

const save = (name, value) => writeFile(resolve(directory, name), JSON.stringify(value, null, 2), { flag: 'wx' })
const button = name => `[...${panel}.querySelectorAll('button')].find(el => el.textContent.trim() === ${JSON.stringify(name)})`
const dimensions = (width, height) => browser.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false })

browser.on('Network.requestWillBeSent', ({ requestId, request }) => {
  const url = new URL(request.url)
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return
  const local = url.hostname === '127.0.0.1' && ['5199', '8029'].includes(url.port)
  const approved = local && [`${api}/search-plan`, `${api}/search`].includes(url.pathname)
  network.set(requestId, { method: request.method, origin: url.origin, path: local ? url.pathname : '[external path withheld]',
    local, approved, hasRange: Object.keys(request.headers).some(name => name.toLowerCase() === 'range') })
})
browser.on('Network.responseReceived', ({ requestId, response }) => {
  const entry = network.get(requestId)
  if (entry) entry.status = response.status
})
browser.on('Network.loadingFinished', ({ requestId }) => finished.add(requestId))

async function response(path, timeout = 85000) {
  const until = Date.now() + timeout
  while (Date.now() < until) {
    const entry = [...network].find(([id, record]) => finished.has(id) && record.method === 'POST' && record.path === `${api}${path}`)
    if (entry) {
      const [requestId, record] = entry
      const { body, base64Encoded } = await browser.send('Network.getResponseBody', { requestId })
      return { status: record.status, body: JSON.parse(base64Encoded ? Buffer.from(body, 'base64').toString() : body) }
    }
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  throw new Error(`No loopback response for ${path}`)
}

async function capture(file, selector) {
  await browser.evaluate(`(() => {
    const element = ${selector};
    element.scrollIntoView({ block: 'start' });
    for (let ancestor = element.parentElement; ancestor; ancestor = ancestor.parentElement) {
      if (ancestor.scrollTop > 0 && /auto|scroll/.test(getComputedStyle(ancestor).overflowY)) {
        ancestor.scrollTop = Math.max(0, ancestor.scrollTop - 75);
        break;
      }
    }
  })()`)
  await browser.evaluate('document.fonts.ready.then(() => true)')
  await browser.screenshot(resolve(directory, file))
  check.captured.push(file)
}

try {
  await browser.send('Network.enable')
  if (savedResponse) {
    const original = JSON.parse(await readFile(savedResponse, 'utf8'))
    assert.equal(original.status, 200)
    assert.equal(original.body.data_nature, 'live')
    browser.on('Fetch.requestPaused', ({ requestId, request }) => {
      if (request.method !== 'POST') void browser.send('Fetch.continueRequest', { requestId })
      else void browser.send('Fetch.fulfillRequest', { requestId, responseCode: 200, responseHeaders: [
        { name: 'Content-Type', value: 'application/json' },
        { name: 'Access-Control-Allow-Origin', value: new URL(navigation).origin },
      ], body: Buffer.from(JSON.stringify(original.body)).toString('base64') })
    })
    await browser.send('Fetch.enable', { patterns: [{ urlPattern: `http://127.0.0.1:8029${api}/search` }] })
    check.replayedRecordedResponse = true
  }
  await dimensions(1920, 1080)
  await browser.send('Page.navigate', { url: `${navigation}?view=${encodeURIComponent('遥感数据')}` })
  await browser.until(`${panel}?.innerText.includes('无需账号或 Token')`, 30000)
  await browser.evaluate(`${button('本机核对范围与日期')}.click()`)
  const { status, body: plan } = await response('/search-plan')
  assert.equal(status, 200)
  const { plan_id: planId, ...scope } = plan
  assert.match(planId, /^[a-f0-9]{32}$/)
  assert.deepEqual(scope, {
    provider_id: 'earth-search', api: 'https://earth-search.aws.element84.com/v1', bbox_crs: 'EPSG:4326',
    request: { collections: ['sentinel-2-c1-l2a'], bbox: [114.16, 27.41, 114.29, 27.59],
      datetime: '2026-10-11T00:00:00Z/2026-10-20T23:59:59.999Z', query: { 'eo:cloud_cover': { lte: 20 } }, limit: 20 },
    max_items_total: 40, metadata_only: true, asset_access: false, download: false,
  })
  await save('g3-search-plan.json', { ...scope, confirmed_aoi: true, confirmed_dates_and_filter: true })
  const submit = button('确认并查询 Earth Search')
  await browser.until(`${submit}?.disabled === true`)
  await capture(`${prefix}-authorized-plan.png`, `${panel}.querySelector('form + div')`)
  const consents = `${panel}.querySelectorAll('input[type=checkbox]')`
  await browser.evaluate(`${consents}[0].click()`)
  assert.equal(await browser.evaluate(`${submit}.disabled`), true)
  await browser.evaluate(`${consents}[1].click()`)
  assert.equal(await browser.evaluate(`${submit}.disabled`), false)
  await browser.evaluate(`${submit}.click()`)
  const requested = await response('/search')
  await save('g3-loopback-response.json', requested)
  if (requested.status !== 200) {
    await browser.until(`!!${panel}.querySelector('[role=alert]')`)
    await capture(`${prefix}-error.png`, `${panel}.querySelector('[role=alert]')`)
    throw new Error(`HikingGIS search returned HTTP ${requested.status}: ${requested.body?.detail?.code}`)
  }
  const data = requested.body
  assert.equal(data.data_nature, 'live')
  assert.equal(data.cached, false)
  assert.deepEqual(data.query, scope.request)
  assert.ok(data.counts.received <= 40)
  await browser.until(`${list}?.innerText.includes('真实在线目录')`)
  assert.deepEqual(await browser.evaluate(`[...${list}.querySelectorAll('.earth-search-item summary')].map(row => row.firstChild.textContent.trim())`),
    data.products.map(product => product.item_id))

  for (const [width, height] of [[1920, 1080], [1366, 768]]) {
    await dimensions(width, height)
    const size = await browser.evaluate(`({ width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth,
      fits: ${list}.getBoundingClientRect().right <= innerWidth })`)
    assert.deepEqual(size, { width, height, scrollWidth: width, fits: true })
    check.sizes.push(size)
    await capture(`${prefix}-results-${width}x${height}.png`, list)
  }
  assert.equal(browser.errors.length, 0)
  check.results = data.products.length
} catch (error) {
  check.failure = String(error)
  throw error
} finally {
  const entries = [...network.values()]
  check.browserUncaughtErrors = browser.errors.length
  check.requests = entries.filter(row => !row.local || row.approved || row.path.startsWith('/api/'))
  check.externalRequests = entries.filter(row => !row.local).length
  check.rangeRequests = entries.filter(row => row.hasRange).length
  check.assetRequests = entries.filter(row => /\/(preview|download)(\/|$)|\.(tif|tiff|jp2)\b|\/api\/imagery\//i.test(row.path)).length
  check.searchPosts = entries.filter(row => row.method === 'POST' && row.path === `${api}/search`).length
  await save('g3-browser-network.json', check)
  browser.close()
  assert.equal(check.externalRequests + check.rangeRequests + check.assetRequests, 0)
  assert.equal(check.searchPosts, 1)
  console.log(`G3 screenshots ${check.captured.length}; Chrome assets/Range/external 0; local search ${check.searchPosts}`)
}
