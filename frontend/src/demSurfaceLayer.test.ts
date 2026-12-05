import { describe, expect, it } from 'vitest'
import { parseDemSurface } from './demSurfaceLayer'

const hash = 'a'.repeat(64)
const grid = () => ({ format: 'hikinggis-dem-grid-v1', horizontal_crs: 'EPSG:4326', vertical_datum: 'WGS84 ellipsoidal height, metres', stride_pixels: 1, source_sha256: hash, vertices: [[0, 0, 0], [1, 0, 12], [0, 1, 5]], triangles: [[0, 1, 2]] })

describe('DEM 网格校验', () => {
  it('接受有效的真实零高程', () => { expect(parseDemSurface(grid(), hash).vertices[0][2]).toBe(0) })
  it('拒绝不同源哈希和错误高程基准', () => {
    expect(() => parseDemSurface(grid(), 'b'.repeat(64))).toThrow()
    expect(() => parseDemSurface({ ...grid(), vertical_datum: 'EGM2008' }, hash)).toThrow()
  })
  it('拒绝降采样产品和损坏三角形索引', () => {
    expect(() => parseDemSurface({ ...grid(), stride_pixels: 3 }, hash)).toThrow()
    expect(() => parseDemSurface({ ...grid(), triangles: [[0, 1, 4]] }, hash)).toThrow()
  })
})
