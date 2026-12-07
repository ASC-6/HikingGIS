import { describe, expect, it } from 'vitest'
import type { LandscapeGrid, LandscapeViewshed } from './api'
import { northUpGrid, radiusOutline, rasterColor, viewshedObserver } from './landscapeLayers'

const grid: LandscapeGrid = {
  dataset_id: 'demo', source: 'fixture', license: 'test', source_sha256: '', horizontal_crs: 'EPSG:4326',
  vertical_datum: 'WGS84 ellipsoidal height, metres', width: 2, height: 2,
  transform: [.01, 0, 114, 0, -.01, 28], bounds_wgs84: { west: 114, south: 27.98, east: 114.02, north: 28 },
  persisted: false, algorithm: 'test',
}

describe('landscape spatial layers', () => {
  it('checks the affine outer edges, orientation, CRS and matrix dimensions', () => {
    const cells = [[1, null], [2, 3]]
    expect(northUpGrid(grid, cells)).toEqual(grid.bounds_wgs84)
    expect(() => northUpGrid({ ...grid, horizontal_crs: 'EPSG:32650' }, cells)).toThrow()
    expect(() => northUpGrid({ ...grid, transform: [.01, .001, 114, 0, -.01, 28] }, cells)).toThrow()
    expect(() => northUpGrid({ ...grid, bounds_wgs84: { ...grid.bounds_wgs84, west: 114.005 } }, cells)).toThrow()
    expect(() => northUpGrid(grid, [[1, 2], [3]])).toThrow()
  })

  it('separates NoData, flat aspect and viewshed outside cells from valid zeros', () => {
    expect(rasterColor(null, 'aspect_deg', 0, 360)).toBeNull()
    expect(rasterColor(359, 'aspect_deg', 0, 360)).toEqual(rasterColor(0, 'aspect_deg', 0, 360))
    expect(rasterColor(90, 'aspect_deg', 0, 360)).not.toEqual(rasterColor(0, 'aspect_deg', 0, 360))
    expect(rasterColor(-1, 'viewshed', -2, 1)).toBeNull()
    expect(rasterColor(-2, 'viewshed', -2, 1)).not.toEqual(rasterColor(0, 'viewshed', -2, 1))
    expect(rasterColor(0, 'slope_deg', 0, 50)).not.toBeNull()
  })

  it('uses the snapped cell centre and metric radius for the display outline', () => {
    const result: LandscapeViewshed = { ...grid, cells: [[-1, -1], [1, 0]], observer_cell: [1, 0],
      parameters: { radius_m: 200, observer_height_m: 1.7 }, area_m2: { visible_m2: 1, hidden_m2: 1, unknown_m2: 0, valid_m2: 2 }, limitations: '' }
    const { lon, lat, radius } = viewshedObserver(result)
    expect(lon).toBeCloseTo(114.005)
    expect(lat).toBeCloseTo(27.985)
    const circle = radiusOutline(lon, lat, radius)
    expect(circle).toHaveLength(64)
    expect((circle[0][1] - lat) * Math.PI / 180 * 6371008.8).toBeCloseTo(200)
  })
})
