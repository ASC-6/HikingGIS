import { Cartesian3, Cartographic, Math as CesiumMath, SceneTransforms, type Cartesian2, type Scene } from 'cesium'
import type { ProfilePoint } from './api'
import type { RoutePickTarget } from './drapedRouteLayer'
import type { SceneRouteModel } from './sceneRouteModel'

export function sceneClickAction(target: RoutePickTarget | undefined, hasDem: boolean, selecting = false): 'line-of-sight' | 'route' | 'elevation' | 'none' {
  if (selecting) return hasDem ? 'line-of-sight' : 'none'
  if (target) return 'route'
  return hasDem ? 'elevation' : 'none'
}

/** Hit testing uses screen pixels only to identify the part of the rendered line under the pointer. */
export function closestScreenEdge(points: Array<Cartesian2 | undefined>, pointer: Cartesian2) {
  let best: { edgeIndex: number; fraction: number; distance: number } | undefined
  for (let index = 0; index < points.length - 1; index++) {
    const start = points[index], end = points[index + 1]
    if (!start || !end) continue
    const dx = end.x - start.x, dy = end.y - start.y
    const lengthSquared = dx * dx + dy * dy
    const projection = lengthSquared ? ((pointer.x - start.x) * dx + (pointer.y - start.y) * dy) / lengthSquared : 0
    const fraction = Math.max(0, Math.min(1, projection))
    const distance = (start.x + dx * fraction - pointer.x) ** 2 + (start.y + dy * fraction - pointer.y) ** 2
    if (!best || distance < best.distance) best = { edgeIndex: index, fraction, distance }
  }
  return best
}

export function pickedRoutePosition(scene: Scene, pointer: Cartesian2, target: RoutePickTarget) {
  if (target.kind === 'feature') return { lon: target.point.lon, lat: target.point.lat, hint: undefined }
  const { line, positions } = target
  if (positions.length === 1) {
    const [lon, lat] = line.coordinates[0]
    return { lon, lat, hint: line.firstVertexIndex }
  }
  const nearest = closestScreenEdge(positions.map(point => SceneTransforms.worldToWindowCoordinates(scene, point)), pointer)
  if (!nearest) return undefined
  const point = Cartesian3.lerp(positions[nearest.edgeIndex], positions[nearest.edgeIndex + 1], nearest.fraction, new Cartesian3())
  const location = Cartographic.fromCartesian(point)
  if (!location) return undefined
  return {
    lon: CesiumMath.toDegrees(location.longitude), lat: CesiumMath.toDegrees(location.latitude),
    hint: { edgeIndex: line.firstVertexIndex + nearest.edgeIndex, fraction: nearest.fraction },
  }
}

export function pickedProfile(
  scene: Scene, pointer: Cartesian2, target: RoutePickTarget, model: SceneRouteModel,
): ProfilePoint | undefined {
  if (target.kind === 'feature') return target.point
  const position = pickedRoutePosition(scene, pointer, target)
  if (position) return model.profileFromRun(target.line.runIndex, position.lon, position.lat, position.hint)
}
