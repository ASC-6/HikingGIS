import { parentTile, tileUrl, type ViewTile } from './tiandituRouteMap'
import { checkedTile, TileFailure, type TileReason } from './tileResponse'

const id = (t: ViewTile) => [t.z, t.column, t.row].join('/')
export type LoadedTile = ViewTile & { url: string }
export interface TileStatus { settled: boolean; total: number; ready: number; reason?: TileReason }

// Keep old visible tiles while replacing them. Never schedule parents for a
// denied request and stop queuing on throttling, redirects or systematic errors.
export function createViewTiles(key: string, publish: (tiles: LoadedTile[], missing: number, info: TileStatus) => void) {
  const loaded = new Map<string, LoadedTile>()
  const busy = new Map<string, AbortController>()
  const failed = new Map<string, TileReason>()
  let halted: TileReason | undefined
  let targets: ViewTile[] = []
  let closed = false
  async function load(tile: ViewTile) {
    const name = id(tile)
    const controller = new AbortController()
    busy.set(name, controller)
    const timeout = setTimeout(() => controller.abort(), 8000)
    try {
      const blob = await checkedTile(tileUrl(key, tile), controller.signal)
      if (closed || busy.get(name) !== controller) return
      loaded.set(name, { ...tile, url: URL.createObjectURL(blob) })
    } catch (error) {
      if (closed || busy.get(name) !== controller) return
      const reason = controller.signal.aborted ? 'timeout' : error instanceof TileFailure ? error.reason : 'network'
      failed.set(name, reason)
      if (['rate', 'permission', 'redirect'].includes(reason)) halted = reason
      if (!halted && reason !== 'missing' && failed.size >= 5 && !loaded.size &&
          [...failed.values()].every(v => v === reason)) halted = reason
    } finally {
      clearTimeout(timeout)
      if (busy.get(name) === controller) { busy.delete(name); pump() }
    }
  }
  function pump() {
    if (closed) return
    const missing = targets.filter(t => failed.has(id(t)))
    const parents = missing.filter(t => t.z > 1 && failed.get(id(t)) === 'missing').map(parentTile)
    const wanted = new Map([...targets, ...parents].map(t => [id(t), t]))
    for (const [name, c] of busy) if (!wanted.has(name)) { busy.delete(name); c.abort() }
    for (const [name, tile] of wanted) {
      if (halted || busy.size >= 5) break
      if (!busy.has(name) && !failed.has(name) && !loaded.has(name)) void load(tile)
    }
    const pending = targets.filter(t => !loaded.has(id(t)))
    for (const [name, t] of loaded) {
      if (wanted.has(name)) continue
      const overlaps = pending.some(p => t.x < p.x + p.size && t.x + t.size > p.x &&
        t.y < p.y + p.size && t.y + t.size > p.y)
      if (overlaps && loaded.size <= 64) continue
      URL.revokeObjectURL(t.url)
      loaded.delete(name)
    }
    const count = halted ? pending.length : missing.length
    const reason = count ? halted ?? failed.get(id(missing[0])) : undefined
    publish([...loaded.values()].sort((a, b) => a.z - b.z), count,
      { settled: busy.size === 0, total: targets.length, ready: targets.length - pending.length, reason })
  }
  return {
    update(tiles: ViewTile[]) { targets = tiles; failed.clear(); pump() },
    dispose() {
      closed = true
      busy.forEach(c => c.abort())
      busy.clear()
      loaded.forEach(t => URL.revokeObjectURL(t.url))
      loaded.clear()
    },
  }
}
