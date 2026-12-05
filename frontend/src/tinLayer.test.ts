import { describe, expect, it, vi } from 'vitest'
import type { Primitive, Viewer } from 'cesium'
import { createTinLayer, parseTin, tinEdgeIndices } from './tinLayer'

const document = { format: 'hikinggis-tin-v1', vertices_lon_lat_ellipsoidal_m: [[1, 2, 100], [1.01, 2, 101], [1, 2.01, 102], [1.01, 2.01, 103]], triangles: [[0, 1, 2], [1, 3, 2]] }
const metadata = { vertex_count: 4, triangle_count: 2, sampling_stride_pixels: 6, source: 'FABDEM V1-2', vertical_datum: 'WGS84 ellipsoidal height, metres', nominal_source_resolution: 'approximately 30 m' }

describe('TIN data and resource lifecycle', () => {
  it('validates the actual format and produces unique Delaunay edges', () => {
    const data = parseTin(document, metadata)
    expect(data.vertices[0]).toEqual([1, 2, 100])
    expect(data.stats).toMatchObject({ vertexCount: 4, triangleCount: 2, samplingStridePixels: 6 })
    expect([...tinEdgeIndices(data.triangles)]).toEqual([0, 1, 1, 2, 0, 2, 1, 3, 2, 3])
  })

  it('rejects invalid coordinates, indices, metadata and vertical datum', () => {
    expect(() => parseTin(document, { ...metadata, vertex_count: 3 })).toThrow()
    expect(() => parseTin(document, { ...metadata, vertical_datum: 'EGM2008' })).toThrow()
    expect(() => parseTin({ ...document, triangles: [[0, 1, 5]] }, { ...metadata, triangle_count: 1 })).toThrow()
    expect(() => parseTin({ ...document, vertices_lon_lat_ellipsoidal_m: [[181, 2, 3], ...document.vertices_lon_lat_ellipsoidal_m.slice(1)] }, metadata)).toThrow()
  })

  it('creates only one primitive, removes it, recreates it and disposes without residue', () => {
    const members = new Set<Primitive>()
    const add = vi.fn((primitive: Primitive) => { members.add(primitive); return primitive })
    const remove = vi.fn((primitive: Primitive) => { const existed = members.delete(primitive); if (existed) primitive.destroy(); return existed })
    const render = vi.fn()
    const viewer = { isDestroyed: () => false, scene: { primitives: { add, remove, destroyPrimitives: true }, requestRender: render } } as unknown as Viewer
    const layer = createTinLayer(viewer, parseTin(document, metadata))
    layer.setVisible(true)
    layer.setVisible(true)
    expect(members.size).toBe(1)
    expect(add).toHaveBeenCalledTimes(1)
    layer.setVisible(false)
    expect(members.size).toBe(0)
    expect(layer.visible).toBe(false)
    layer.setVisible(true)
    layer.dispose()
    layer.dispose()
    layer.setVisible(true)
    expect(members.size).toBe(0)
    expect(add).toHaveBeenCalledTimes(2)
    expect(remove).toHaveBeenCalledTimes(2)
    expect(render).toHaveBeenCalledTimes(4)
  })
})
