import { ArcType, Cartesian3, Color, type Entity, type Viewer } from 'cesium'

export type HeightPoint = [number, number, number]
export interface DrapedRoute {
  segments: Array<{ segment_index: number; coordinates: HeightPoint[] }>
  start: HeightPoint | null
  end: HeightPoint | null
}

/** Owns route and endpoint entities without ever joining source or NoData breaks. */
export function createDrapedRouteLayer(viewer: Viewer, route: DrapedRoute) {
  const lines: Entity[] = []
  let start: Entity | undefined
  let end: Entity | undefined
  let disposed = false
  const valid = (p: HeightPoint) => p.length === 3 && p.every(Number.isFinite) && Math.abs(p[0]) <= 180 && Math.abs(p[1]) <= 90
  const position = (p: HeightPoint) => Cartesian3.fromDegrees(p[0], p[1], p[2])
  try {
    for (const segment of route.segments) {
      if (segment.coordinates.length < 2) continue
      if (!segment.coordinates.every(valid)) throw new Error('贴地路线坐标无效')
      lines.push(viewer.entities.add({ polyline: { positions: segment.coordinates.map(position), width: 4, material: Color.fromCssColorString('#fa733b'), arcType: ArcType.NONE } }))
    }
    if (route.start) {
      if (!valid(route.start)) throw new Error('起点坐标无效')
      start = viewer.entities.add({ position: position(route.start), point: { pixelSize: 11, color: Color.fromCssColorString('#42cf82'), outlineColor: Color.BLACK, outlineWidth: 2 } })
    }
    if (route.end) {
      if (!valid(route.end)) throw new Error('终点坐标无效')
      end = viewer.entities.add({ position: position(route.end), point: { pixelSize: 11, color: Color.fromCssColorString('#f34848'), outlineColor: Color.BLACK, outlineWidth: 2 } })
    }
  } catch (error) {
    for (const entity of lines) viewer.entities.remove(entity)
    if (start) viewer.entities.remove(start)
    if (end) viewer.entities.remove(end)
    throw error
  }
  return {
    setRouteVisible(value: boolean) { if (!disposed) { lines.forEach(entity => { entity.show = value }); viewer.scene.requestRender() } },
    setStartVisible(value: boolean) { if (!disposed && start) { start.show = value; viewer.scene.requestRender() } },
    setEndVisible(value: boolean) { if (!disposed && end) { end.show = value; viewer.scene.requestRender() } },
    dispose() {
      if (disposed) return
      disposed = true
      if (!viewer.isDestroyed()) {
        for (const entity of lines) viewer.entities.remove(entity)
        if (start) viewer.entities.remove(start)
        if (end) viewer.entities.remove(end)
        viewer.scene.requestRender()
      }
    },
  }
}
