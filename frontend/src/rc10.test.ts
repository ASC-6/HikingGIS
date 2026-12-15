import { expect, it } from 'vitest'
import { canvasView, mercatorBounds, visibleTiandituTiles, parentTile } from './tiandituRouteMap'
import { automaticDem } from './sceneTerrain'
import type { CatalogProduct, DemCandidate } from './api'
import { recommendImagery, type DisplayProduct } from './sentinel'

it.each([[2400, 320], [800, 980], [1600, 600]])('covers the canvas %ix%i', (w, h) => {
  const b = mercatorBounds({ west: 120, east: 120.05, north: 32.05, south: 32 })!
  const v = canvasView({ x: -1300, y: 345, w: 500, h: 460 }, w, h)
  const tiles = visibleTiandituTiles(b, v, w)
  expect(tiles.length).toBeLessThanOrEqual(24)
  for (const x of [v.x, v.x + v.w]) for (const y of [v.y, v.y + v.h]) {
    const tile = tiles.find(t => t.x <= x && t.x + t.size >= x && t.y <= y && t.y + t.size >= y)!
    expect(tile).toBeDefined()
    expect(parentTile(tile).x).toBeLessThanOrEqual(tile.x)
  }
})
it('uses full track coverage and the best AOI, defers ties', () => {
  const vertical_datum = 'WGS84 ellipsoidal height, metres'
  const candidates = [1, .8, .5].map((aoi_coverage_ratio, i) => ({ dataset_id: String(i), vertical_datum,
    coverage: { aoi_coverage_ratio, route_coverage_ratio: i === 0 ? .8 : 1 } })) as DemCandidate[]
  const products = candidates.map(c => ({ ...c, horizontal_crs: 'EPSG:4326', status: 'ready', format: 'hikinggis-dem-grid-v1' })) as CatalogProduct[]
  expect(automaticDem(candidates, products)).toBe('1')
  candidates[2].coverage!.aoi_coverage_ratio = .8
  expect(automaticDem(candidates, products)).toBeNull()
  expect(automaticDem(candidates, [])).toBeNull()
})
it('rejects stale files and ranks local imagery by route points', () => {
  const items = [1, 2, 3].map(east => ({ availability: east === 3 ? 'missing' : 'ready', files_present: true,
    valid_pct: 98, bounds: { west: 0, east, south: 0, north: 1 } })) as DisplayProduct[]
  expect(recommendImagery(items, [{ coordinates: [[1, 1], [2, 1], [3, 1]] }])?.item).toBe(items[1])
  expect(recommendImagery(items, [{ coordinates: [[4, 1]] }])).toBeUndefined()
})
