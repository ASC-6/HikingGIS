import { describe, expect, it } from 'vitest'
import { mercatorBounds, mercatorY, tileUrl, visibleTiandituTiles } from './tiandituRouteMap'

describe('路线图天地图瓦片', () => {
  it('瓦片边界与路线投影使用同一墨卡托网格', () => {
    const area = mercatorBounds({ west: 110, east: 110.08, north: 30.08, south: 30 })!
    const tiles = visibleTiandituTiles(area, { x: 0, y: 0, w: 1000, h: 1000 * area.height / area.width })
    expect(tiles.length).toBeGreaterThan(1)
    expect(tiles.length).toBeLessThanOrEqual(24)
    const tile = tiles[0]
    expect(area.top + tile.y * area.width / 1000).toBeCloseTo(tile.row / 2 ** tile.z, 12)
    const edge = Math.atan(Math.sinh(Math.PI * (1 - 2 * tile.row / 2 ** tile.z))) * 180 / Math.PI
    expect(mercatorY(edge)).toBeCloseTo(tile.row / 2 ** tile.z, 12)
    expect(new URL(tileUrl('fixture', tile)).searchParams.get('TILECOL')).toBe(String(tile.column))
  })
  it('近景请求不超过 z18，异常经度范围不启用', () => {
    const area = mercatorBounds({ west: 110, east: 110.00001, north: 30.00001, south: 30 })!
    expect(visibleTiandituTiles(area, { x: 0, y: 0, w: 1000, h: 1000 })[0]?.z).toBe(18)
    expect(mercatorBounds({ west: -175, east: 175, north: 30, south: 29 })).toBeNull()
  })
})
