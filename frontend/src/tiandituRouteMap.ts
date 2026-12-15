import type { MapBounds, MapView } from './routeMap'
import { TDT_MAX_LEVEL, tiandituTileTemplate } from './tiandituOnlineBase'

const maxLatitude = 85.0511287798066
export function mercatorY(lat: number) {
  const r = Math.max(-maxLatitude, Math.min(maxLatitude, lat)) * Math.PI / 180
  return (1 - Math.asinh(Math.tan(r)) / Math.PI) / 2
}
export function mercatorBounds(b: MapBounds) {
  if (!Object.values(b).every(Number.isFinite) || b.west < -180 || b.east > 180 ||
      b.east - b.west > 180 || b.south < -maxLatitude || b.north > maxLatitude) return null
  const left = (b.west + 180) / 360, width = (b.east - b.west) / 360
  const top = mercatorY(b.north), height = mercatorY(b.south) - top
  return width > 0 && height > 0 ? { left, top, width, height } : null
}
export interface ViewTile { z: number; column: number; row: number; x: number; y: number; size: number }
export function visibleTiandituTiles(area: NonNullable<ReturnType<typeof mercatorBounds>>, view: MapView, pixels = 1280): ViewTile[] {
  const unit = area.width / 1000
  const left = area.left + view.x * unit, top = area.top + view.y * unit
  const width = view.w * unit
  if (!(width > 0 && view.h > 0)) return []
  if (left >= 1 || top >= 1 || left + width <= 0 || top + view.h * unit <= 0) return []
  const level = Math.min(TDT_MAX_LEVEL, Math.max(1, Math.round(Math.log2(pixels / 256 / width))))
  for (let z = level; z >= 1; z--) {
    const n = 2 ** z
    const clamp = (v: number) => Math.max(0, Math.min(n - 1, v))
    const x1 = clamp(Math.floor(left * n)), y1 = clamp(Math.floor(top * n))
    const x2 = clamp(Math.ceil((left + width) * n) - 1), y2 = clamp(Math.ceil((top + view.h * unit) * n) - 1)
    if ((x2 - x1 + 1) * (y2 - y1 + 1) > 24) continue
    const tiles: ViewTile[] = []
    for (let row = y1; row <= y2; row++) for (let column = x1; column <= x2; column++) {
      tiles.push({ z, row, column, size: 1 / n / unit, x: (column / n - area.left) / unit, y: (row / n - area.top) / unit })
    }
    return tiles
  }
  return []
}
export function tileUrl(key: string, tile: ViewTile) {
  return tiandituTileTemplate(key).replace('{z}', String(tile.z)).replace('{x}', String(tile.column)).replace('{y}', String(tile.row))
}

// SVG xMidYMid meet uses the smaller scale. Expand the camera to include
// the bands on either side of the nominal viewBox at that same scale.
export function canvasView(view: MapView, width: number, height: number) {
  const scale = Math.min(width / view.w, height / view.h)
  const w = width / scale, h = height / scale
  return { x: view.x + (view.w - w) / 2, y: view.y + (view.h - h) / 2, w, h }
}
export function parentTile(t: ViewTile) {
  return { z: t.z - 1, row: t.row >> 1, column: t.column >> 1,
    x: t.x - (t.column % 2) * t.size, y: t.y - (t.row % 2) * t.size, size: t.size * 2 }
}
