import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'

const settle = (ms = 500) => new Promise(resolve => setTimeout(resolve, ms))

export async function instrumentPC(b) {
  await b.send('Page.addScriptToEvaluateOnNewDocument', { source: `
    (() => {
      const events = [], seen = new WeakSet(), contexts = []
      const getContext = HTMLCanvasElement.prototype.getContext
      HTMLCanvasElement.prototype.getContext = function(kind, ...options) {
        const context = getContext.call(this, kind, ...options)
        if (context && /^webgl/.test(kind) && !seen.has(context)) {
          seen.add(context)
          const record = { canvas: new WeakRef(this), gl: new WeakRef(context), kind, created: 0, deleted: 0 }
          contexts.push(record)
          const createTexture = context.createTexture
          const deleteTexture = context.deleteTexture
          const textures = new WeakSet()
          context.createTexture = function() {
            const texture = createTexture.call(this)
            if (texture) { textures.add(texture); record.created++ }
            return texture
          }
          context.deleteTexture = function(texture) {
            if (texture && textures.delete(texture)) record.deleted++
            return deleteTexture.call(this, texture)
          }
        }
        return context
      }
      for (const type of ['pointerdown','pointermove','pointerup','contextmenu','wheel','webglcontextlost']) {
        document.addEventListener(type, event => {
          const where = event.target?.closest?.('.gis-map-content, .gis-sidebar')
          if (!where) return
          const row = {type, button: event.button, buttons: event.buttons,
            zone: where.classList.contains('gis-sidebar') ? 'sidebar' : 'map'}
          events.push(row)
          if (events.length > 500) events.shift()
          queueMicrotask(() => { row.prevented = event.defaultPrevented })
        }, {capture: true, passive: true})
      }
      window.pcAcceptance = { events, contexts }
    })()
  ` })
}
const region = selector => `(() => {
  const r = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect()
  return { x: Math.round(r.left + r.width * .5), y: Math.round(r.top + r.height * .52) }
})()`

async function frame(b, x, y) {
  const shot = await b.send('Page.captureScreenshot', { format: 'png',
    clip: { x: x - 100, y: y - 70, width: 200, height: 140, scale: 1 } })
  return createHash('sha256').update(shot.data).digest('hex')
}

async function gesture(b, button, mask, x, y, drag) {
  await b.send('Input.dispatchMouseEvent', { type: 'mousePressed', button, buttons: mask, x, y, clickCount: 1 })
  if (drag) {
    for (let i = 1; i <= 8; i++) {
      await b.send('Input.dispatchMouseEvent', { type: 'mouseMoved', button, buttons: mask, x: x + i*6, y: y - i*6 })
      await settle(25)
    }
  }
  await b.send('Input.dispatchMouseEvent', { type: 'mouseReleased', button, buttons: 0,
    x: drag ? x + 48 : x, y: drag ? y - 48 : y, clickCount: 1 })
}

const viewBox = b => b.evaluate("document.querySelector('.map-canvas svg')?.getAttribute('viewBox')")
const wheel = (b, x, y, deltaY) => b.send('Input.dispatchMouseEvent',
  { type: 'mouseWheel', x, y, deltaX: 0, deltaY })

export async function mouseMatrix(b, name, clickText, report) {
  const threeD = name === '三维'
  const { x, y } = await b.evaluate(region(threeD ? '.scene-viewer canvas' : '.map-canvas svg'))
  const readMap = threeD ? () => frame(b, x, y) : () => viewBox(b)
  const observe = []
  for (const [button, bit] of [['left',1], ['right',2], ['middle',4]]) {
    await b.evaluate('window.pcAcceptance.events.length = 0')
    const beforeClick = await readMap()
    await gesture(b, button, bit, x, y, false)
    await settle(100)
    const clickEvents = await b.evaluate('window.pcAcceptance.events.slice()')
    const beforeDrag = await readMap()
    if (!threeD && button === 'left') {
      await b.click('.map-controls button[aria-label="放大地图"]')
      await settle(100)
    }
    const startDrag = await readMap()
    await gesture(b, button, bit, x, y, true)
    await settle(600)
    const events = await b.evaluate('window.pcAcceptance.events.slice()')
    const moves = events.filter(event => event.type === 'pointermove' && (event.buttons & bit) === bit && event.zone === 'map')
    assert.ok(moves.length >= 4 && events.some(event => event.type === 'pointerup' && event.zone === 'map'),
      JSON.stringify({ name, button, events }))
    const dragChanged = startDrag !== await readMap()
    observe.push({ button, downAndUp: clickEvents.some(event => event.type === 'pointerdown') &&
      clickEvents.some(event => event.type === 'pointerup'), clickChanged: beforeClick !== beforeDrag,
      moves: moves.length, dragChanged, contextmenu: events.filter(event => event.type === 'contextmenu').map(event => event.prevented) })
    if (threeD || button === 'left') assert.ok(dragChanged, name + ' ' + button + ' did not change the map')
    await clickText(threeD ? '复位视角' : '复位范围')
    await settle(500)
  }
  const beforeWheel = await readMap()
  await wheel(b, x, y, -360)
  await settle(900)
  const wheelChanged = beforeWheel !== await readMap()
  assert.ok(wheelChanged, name + ' wheel did not change the map')

  await b.evaluate("document.querySelector('.gis-sidebar').scrollTop = 0")
  const sidebar = await b.evaluate(region('.gis-sidebar'))
  const beforeSidebar = await readMap()
  await b.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: sidebar.x, y: sidebar.y })
  await wheel(b, sidebar.x, sidebar.y, 450)
  await settle(700)
  const scrollTop = await b.evaluate("document.querySelector('.gis-sidebar').scrollTop")
  const sidebarMovedMap = beforeSidebar !== await readMap()
  assert.ok(scrollTop > 0, name + ' sidebar did not scroll')
  assert.ok(!sidebarMovedMap, name + ' sidebar wheel changed the map')
  await b.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y })
  await clickText(threeD ? '复位视角' : '复位范围')
  if (!threeD) {
    await clickText('定位路线')
    await clickText('定位图层')
  }
  report(name + ' PC 鼠标矩阵', { buttons: observe, wheelChanged, scrollTop, sidebarMovedMap })
}

export async function fullscreenMatrix(b, name, clickText, report) {
  await clickText('全屏')
  await b.until("!!document.fullscreenElement || !!document.querySelector('.css-fullscreen')")
  const mode = await b.evaluate("document.fullscreenElement ? 'native' : 'css'")
  await clickText('退出全屏')
  await b.until("!document.fullscreenElement && !document.querySelector('.css-fullscreen')")
  await b.evaluate(`(() => {
    window.realFullscreen = HTMLElement.prototype.requestFullscreen
    HTMLElement.prototype.requestFullscreen = () => Promise.reject(new Error('simulated unavailable'))
  })()`)
  try {
    await clickText('全屏')
    await b.until("!!document.querySelector('.css-fullscreen')")
    await b.send('Input.dispatchKeyEvent', {type: 'rawKeyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27})
    await b.send('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27})
    await b.until("!document.querySelector('.css-fullscreen')")
  } finally {
    await b.evaluate("HTMLElement.prototype.requestFullscreen = window.realFullscreen; delete window.realFullscreen")
  }
  report(name + ' PC 全屏与 Esc', { mode, simulatedCssEscape: true })
}

export async function resources(b, label, samples) {
  await settle(100)
  await b.send('HeapProfiler.collectGarbage')
  const counters = await b.send('Memory.getDOMCounters')
  const usage = await b.send('Runtime.getHeapUsage')
  const webgl = await b.evaluate(`(() => {
    const contexts = window.pcAcceptance.contexts
    const connected = contexts.filter(item => item.canvas.deref()?.isConnected)
    const detachedActive = contexts.filter(item => !item.canvas.deref()?.isConnected && item.gl.deref()?.isContextLost() === false)
    return { everCreated: contexts.length, objectsStillReachable: contexts.filter(item => item.gl.deref()).length,
      detachedActive: detachedActive.length,
      connected: connected.length, canvases: document.querySelectorAll('.scene-viewer canvas').length,
      info: connected.map(item => { const gl = item.gl.deref(); return { kind: item.kind,
        maxTextureSize: gl?.getParameter(gl.MAX_TEXTURE_SIZE), lost: gl?.isContextLost(),
        texturesCreated: item.created, texturesDeleted: item.deleted } }) }
  })()`)
  samples.push({ label, ...counters, heapUsedBytes: usage.usedSize, ...webgl })
  return webgl
}

export async function injectContextLoss(b) {
  const supported = await b.evaluate(`(() => {
    const gl = window.pcAcceptance.contexts.find(item => item.canvas.deref()?.isConnected)?.gl.deref()
    const extension = gl?.getExtension('WEBGL_lose_context')
    if (!extension) return false
    extension.loseContext()
    return true
  })()`)
  if (!supported) return { supported }
  await b.until("window.pcAcceptance.events.some(event => event.type === 'webglcontextlost')")
  return { supported, message: await b.evaluate("document.querySelector('.scene-error, .scene-map-error, [role=alert]')?.textContent?.trim() || null"),
    events: await b.evaluate("window.pcAcceptance.events.filter(event => event.type === 'webglcontextlost')") }
}
