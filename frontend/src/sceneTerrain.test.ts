import { describe, expect, it } from 'vitest'
import type { CatalogProduct, DemCandidate } from './api'
import { automaticDem, extendMeshBounds } from './sceneTerrain'

const datum = 'WGS84 ellipsoidal height, metres'
const candidate: DemCandidate = {
  dataset_id: 'demo', vertical_datum: datum,
  coverage: { route_coverage_ratio: 1, aoi_coverage_ratio: .9, route_method: 'samples', aoi_method: 'samples' },
}
const product: CatalogProduct = {
  dataset_id: candidate.dataset_id, product_id: 'mesh', format: 'hikinggis-dem-grid-v1', status: 'ready',
  horizontal_crs: 'EPSG:4326', vertical_datum: datum, resolution_m: 30, sha256: 'a'.repeat(64), product_version: 'v1',
}

describe('formal three-dimensional scene', () => {
  it('selects a unique compatible registered mesh with route coverage', () => {
    expect(automaticDem([candidate], [product])).toBe('demo')
    expect(automaticDem([candidate], [{ ...product, status: 'invalid' }])).toBeNull()
    expect(automaticDem([candidate], [{ ...product, horizontal_crs: 'EPSG:32650' }])).toBeNull()
    expect(automaticDem([candidate], [{ ...product, dataset_id: 'other' }])).toBeNull()
    expect(automaticDem([candidate], [{ ...product, format: 'quantized-mesh' }])).toBeNull()
  })

  it('leaves unrelated, zero-coverage and ambiguous routes at explicit selection or fallback', () => {
    expect(automaticDem([], [product])).toBeNull()
    expect(automaticDem([{ ...candidate, coverage: { ...candidate.coverage!, route_coverage_ratio: 0 } }], [product])).toBeNull()
    expect(automaticDem([candidate, { ...candidate, dataset_id: 'other' }], [product, { ...product, dataset_id: 'other' }])).toBeNull()
  })

  it('fits the visible surface across chunks in longitude and latitude order', () => {
    const bounds = { west: Infinity, south: Infinity, east: -Infinity, north: -Infinity }
    extendMeshBounds(bounds, [[114.1, 27.2, 850], [114, 27.3, 0]])
    extendMeshBounds(bounds, [[114.2, 27.1, 500]])
    expect(bounds).toEqual({ west: 114, south: 27.1, east: 114.2, north: 27.3 })
  })
})
