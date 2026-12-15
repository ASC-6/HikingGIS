import { describe, expect, it, vi } from 'vitest'
import { Color, PolylineDashMaterialProperty, type Entity, type Viewer } from 'cesium'
import { createDrapedRouteLayer, PRIMARY_ROUTE_COLOR } from './drapedRouteLayer'

describe('贴地路线图层', () => {
  it('单色实线不叠描边，仍可拾取，参考路线仍虚线', () => {
    const add = vi.fn((options: Entity.ConstructorOptions) => ({ show: true, options }))
    const viewer = { entities: { add, remove: vi.fn() }, isDestroyed: () => false, scene: { requestRender: vi.fn() } } as unknown as Viewer
    const route = { segments: [{ segment_index: 0, coordinates: [[1, 1, 0], [1.1, 1, 1]] as [number, number, number][] }], start: null, end: null }
    const layer = createDrapedRouteLayer(viewer, route)
    expect(add).toHaveBeenCalledTimes(1)
    expect(add.mock.calls[0][0].polyline?.material).toEqual(Color.fromCssColorString(PRIMARY_ROUTE_COLOR))
    expect(add.mock.calls[0][0].polyline?.width).toBe(5)
    expect(layer.targetFor(add.mock.results[0].value)?.kind).toBe('line')
    createDrapedRouteLayer(viewer, route, { reference: true })
    expect(add.mock.calls[1][0].polyline?.material).toBeInstanceOf(PolylineDashMaterialProperty)
  })
  it('保留分段并独立控制路线和端点，销毁后移除全部实体', () => {
    const entities: Array<{ show: boolean }> = []
    const viewer = {
      isDestroyed: () => false,
      scene: { requestRender: () => {} },
      entities: {
        add: () => { const entity = { show: true }; entities.push(entity); return entity },
        remove: (entity: { show: boolean }) => { const index = entities.indexOf(entity); if (index >= 0) entities.splice(index, 1); return index >= 0 },
      },
    } as unknown as Viewer
    const layer = createDrapedRouteLayer(viewer, {
      segments: [{ segment_index: 0, coordinates: [[1, 1, 0], [1.1, 1, 1]] }, { segment_index: 1, coordinates: [[1.2, 1, 2], [1.3, 1, 3]] }],
      start: [1, 1, 0], end: [1.3, 1, 3],
    })
    expect(entities).toHaveLength(4)
    layer.setRouteVisible(false)
    expect(entities.map(entity => entity.show)).toEqual([false, false, true, true])
    layer.setStartVisible(false)
    expect(entities.map(entity => entity.show)).toEqual([false, false, false, true])
    layer.dispose()
    expect(entities).toHaveLength(0)
    layer.dispose()
  })

  it('保留着色区段的拾取范围，并独立切换路线特征点', () => {
    const add = vi.fn(() => ({ show: true }))
    const viewer = {
      isDestroyed: () => false,
      scene: { requestRender: vi.fn() },
      entities: { add, remove: vi.fn() },
    } as unknown as Viewer
    const point = { distance_m: 30, segment_index: 2, lon: 1, lat: 1, elevation_m: 15, slope_pct: 8 }
    const line = { runIndex: 3, firstVertexIndex: 5, coordinates: [[1, 1, 0], [1.001, 1, 1]] as [number, number, number][] }
    const layer = createDrapedRouteLayer(viewer, { segments: [], start: null, end: null }, {
      sections: [line],
      features: [{ point, coordinate: [1, 1, 0], label: '最高点' }],
    })
    const [lineEntity, feature] = add.mock.results.map(result => result.value)
    expect(layer.targetFor(lineEntity)).toMatchObject({ kind: 'line', line })
    expect(layer.targetFor(feature)).toEqual({ kind: 'feature', point, label: '最高点' })
    layer.setFeaturesVisible(false)
    expect(lineEntity.show).toBe(true)
    expect(feature.show).toBe(false)
    layer.dispose()
    expect(layer.targetFor(feature)).toBeUndefined()
  })
})
