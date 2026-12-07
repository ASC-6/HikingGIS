import { Cartesian2 } from 'cesium'
import { describe, expect, it } from 'vitest'
import { closestScreenEdge, sceneClickAction } from './scenePick'

describe('三维场景拾取', () => {
  it('路线实体优先，空白场景仅在有 DEM 时保留高程查询', () => {
    const target = { kind: 'line' as const, line: { runIndex: 1, firstVertexIndex: 2, coordinates: [] }, positions: [] }
    expect(sceneClickAction(target, true)).toBe('route')
    expect(sceneClickAction(target, false)).toBe('route')
    expect(sceneClickAction(undefined, true)).toBe('elevation')
    expect(sceneClickAction(undefined, false)).toBe('none')
    expect(sceneClickAction(target, true, true)).toBe('line-of-sight')
    expect(sceneClickAction(undefined, true, true)).toBe('line-of-sight')
    expect(sceneClickAction(target, false, true)).toBe('none')
  })

  it('返回点击所在的屏幕线段及其比例，且不跨无法投影的顶点', () => {
    const points = [new Cartesian2(0, 0), new Cartesian2(10, 0), undefined, new Cartesian2(10, 30), new Cartesian2(20, 30)]
    expect(closestScreenEdge(points, new Cartesian2(15, 29))).toEqual({ edgeIndex: 3, fraction: .5, distance: 1 })
    expect(closestScreenEdge([points[0], undefined, points[4]], new Cartesian2(9, 10))).toBeUndefined()
  })
})
