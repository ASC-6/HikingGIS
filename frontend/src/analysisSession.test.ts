import { describe, expect, it } from 'vitest'
import type { AlignedLayer, LandscapeTerrain, LandscapeCorridor } from './api'
import { analysisSession, corridorBinding, factorBinding, isTerrainField } from './analysisSession'
import { cellAt, checkLayer } from './displayGrid'

const ctx = { dataset: 'synthetic', hash: 'a'.repeat(64), track: 'first' }
const key = 'b'.repeat(64)
const layer: AlignedLayer = {
  key, image_url: '/api/imagery/aligned/' + key + '.png', dem_sha256: ctx.hash, grid_sha256: 'c'.repeat(64),
  dataset_id: ctx.dataset, width: 4, height: 3, valid_dem_pixels: 10, intersection_pixels: 5, coverage_pct: 50,
  crs: 'EPSG:4326', display_crs: 'EPSG:4326', transform: [.01, 0, 120, 0, -.01, 32],
  display_transform: [.01, 0, 120, 0, -.01, 32], display_bounds: { north: 32, west: 120, south: 31.97, east: 120.04 },
}
describe('DEM 网格显示边界', () => {
  it('北向上、按像元边缘定位，东、南界和外部不能钳制到边格', () => {
    expect(cellAt(layer.display_bounds, 4, 3, 120, 32)).toEqual({ col: 0, row: 0 })
    expect(cellAt(layer.display_bounds, 4, 3, 120.035, 31.975)).toEqual({ col: 3, row: 2 })
    expect(cellAt(layer.display_bounds, 4, 3, 120.04, 31.98)).toBeNull()
    expect(cellAt(layer.display_bounds, 4, 3, 120, 31.97)).toBeNull()
    expect(cellAt(layer.display_bounds, 4, 3, 119.99, 31.96)).toBeNull()
  })
  it('只接受来源、行列、仿射和范围一致的派生层', () => {
    expect(() => checkLayer(layer, ctx.dataset, ctx.hash, layer)).not.toThrow()
    for (const change of [
      { width: 5 }, { height: 0 }, { intersection_pixels: 11 }, { image_url: '//external/image' },
      { grid_sha256: 'e'.repeat(64) }, { dem_sha256: '' }, { crs: 'EPSG:3857' },
      { display_transform: [.01, 0, 120.005, 0, -.01, 32] },
      { transform: [.01, 0, 120.005, 0, -.01, 32] },
    ]) expect(() => checkLayer({ ...layer, ...change }, ctx.dataset, ctx.hash, layer)).toThrow()
  })
})

const base = { dataset_id: ctx.dataset, source_sha256: ctx.hash, algorithm: 'local' }
const input = { dataset_id: ctx.dataset, dem_sha256: ctx.hash, algorithm: base.algorithm }
const params = { dataset_id: ctx.dataset, relief_window_pixels: 3, hillshade_azimuth_deg: 315, hillshade_altitude_deg: 45 }
const terrain: LandscapeTerrain = {
  ...base, source: 'fixture', license: 'test', horizontal_crs: layer.crs, vertical_datum: 'WGS84 ellipsoid, metres',
  width: 1, height: 1, transform: [.01, 0, 120, 0, -.01, 32],
  bounds_wgs84: { west: 120, north: 32, east: 120.01, south: 31.99 }, persisted: false,
  nodata_rule: 'null', units: { slope_deg: '°', aspect_deg: '°', relief_m: 'm', hillshade: 'grey' },
  fields: { slope_deg: [[null]], aspect_deg: [[null]], relief_m: [[null]], hillshade: [[null]] },
  input_snapshot: { ...input, kind: 'terrain', parameters: params },
}
const corridor: LandscapeCorridor = {
  ...base, track_id: ctx.track, persisted: false, warning: '',
  landcover: { dataset_id: 'wc', sha256: key, source: 'fixture', year: 2021, license: 'test', attribution: '',
    crs: layer.crs, nominal_resolution_m: 10, classes: [], note: '' },
  landcover_statistics: { buffer_m: 123, available: false, classes: [], coverage_pct: 0, valid_area_m2: 0,
    nodata_area_m2: 0, unknown_area_m2: 0, outside_area_m2: 100, warning: '' },
  slope_landcover: { available: false, classes: [], warning: '' },
  input_snapshot: { ...input, kind: 'corridor', route_sha256: 'd'.repeat(64), route_geometry_sha256: 'e'.repeat(64),
    landcover_id: 'wc', landcover_sha256: key, parameters: { dataset_id: ctx.dataset, track_id: ctx.track, buffer_m: 123 } },
}

describe('二维与三维的共享计算', () => {
  it('会话只保留同一路线、同一 DEM 的一组结果，替换后无法找回旧结果', () => {
    const session = analysisSession()
    const first = session.bind(ctx)
    first.width = 123
    first.terrain = terrain
    expect(session.match({ ...ctx })).toBe(first)
    expect(session.find('second')).toBeUndefined()
    expect(session.match({ ...ctx, hash: key })).toBeUndefined()
    expect(session.match({ ...ctx, dataset: 'd' })).toBeUndefined()
    expect(session.bind({ ...ctx, track: 'second' }).terrain).toBeUndefined()
    expect(session.bind(ctx).width).toBe(500)
    session.clear()
    expect(session.find(ctx.track)).toBeUndefined()
  })
  it('因子参数或算法不同，不能绑定为当前计算', () => {
    expect(isTerrainField('aspect_deg')).toBe(true)
    expect(isTerrainField('constructor')).toBe(false)
    expect(factorBinding(terrain, ctx).input.parameters).toEqual(params)
    expect(() => factorBinding({ ...terrain, algorithm: 'other' }, ctx)).toThrow()
    expect(() => factorBinding({ ...terrain, input_snapshot: { ...terrain.input_snapshot!,
      parameters: { ...params, relief_window_pixels: 5 } } }, ctx)).toThrow()
    expect(() => factorBinding(terrain, { ...ctx, hash: key })).toThrow()
  })
  it('走廊用 GPX 文件、分段几何、缓冲距离、DEM 和地类指纹共同核验', () => {
    expect(corridorBinding(corridor, ctx, 123).input.parameters.buffer_m).toBe(123)
    expect(() => corridorBinding(corridor, ctx, 500)).toThrow()
    expect(() => corridorBinding(corridor, { ...ctx, track: 'second' }, 123)).toThrow()
    for (const change of [{ route_geometry_sha256: '' }, { landcover_sha256: ctx.hash }, { route_sha256: '' }]) {
      expect(() => corridorBinding({ ...corridor, input_snapshot: { ...corridor.input_snapshot!, ...change } }, ctx, 123)).toThrow()
    }
  })
})
