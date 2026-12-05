// Local-only Chrome DevTools test helper. Requires an existing Chrome --remote-debugging-port=9226.
import { writeFile } from 'node:fs/promises'

export async function browserSession(port = 9226, newTab = false) {
  const endpoint = `http://127.0.0.1:${port}/json`
  const target = newTab
    ? await (await fetch(`${endpoint}/new?about:blank`, { method: 'PUT' })).json()
    : (await (await fetch(`${endpoint}/list`)).json()).find(t => t.type === 'page')
  if (!target) throw new Error('No local test browser page')
  const socket = new WebSocket(target.webSocketDebuggerUrl)
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject })
  let next = 0
  const pending = new Map()
  const errors = []
  const listeners = new Map()
  socket.onmessage = ({ data }) => {
    const msg = JSON.parse(data)
    listeners.get(msg.method)?.(msg.params)
    if (msg.method === 'Runtime.exceptionThrown') errors.push(msg.params.exceptionDetails)
    if (msg.id && pending.has(msg.id)) { const { resolve, reject } = pending.get(msg.id); pending.delete(msg.id); if (msg.error) reject(new Error(JSON.stringify(msg.error))); else resolve(msg.result) }
  }
  function send(method, params = {}) { return new Promise((resolve, reject) => { const id = ++next; pending.set(id, { resolve, reject }); socket.send(JSON.stringify({ id, method, params })) }) }
  async function evaluate(expression) { const result = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true, userGesture: true }); if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails)); return result.result.value }
  async function until(expression, timeout = 20000) { const start = Date.now(); while (Date.now() - start < timeout) { const value = await evaluate(expression); if (value) return value; await new Promise(r => setTimeout(r, 150)) } throw new Error(`Timed out: ${expression}`) }
  async function click(selector) { return evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`) }
  async function upload(path, ready = "!!document.querySelector('.route-heading') && !document.querySelector('.route-state')") { const { root } = await send('DOM.getDocument'); const { nodeId } = await send('DOM.querySelector', { nodeId: root.nodeId, selector: 'input[type=file]' }); await send('DOM.setFileInputFiles', { nodeId, files: [path] }); await until(ready) }
  async function screenshot(path) { const { data } = await send('Page.captureScreenshot', { format: 'png' }); await writeFile(path, Buffer.from(data, 'base64')) }
  await send('Page.enable'); await send('Runtime.enable')
  return { send, evaluate, until, click, upload, screenshot, errors,
    on: (event, listener) => listeners.set(event, listener), close: () => socket.close() }
}
