import { ArcType, Cartesian3, Color, ColorGeometryInstanceAttribute, GeometryInstance,
  PolylineColorAppearance, PolylineGeometry, Primitive, type Entity, type Viewer } from 'cesium'
import type { LineOfSightResult } from './api'

export const sightKeys = {
  visible: { color: '#29b263', label: '无遮挡线段' },
  blocked: { color: '#e44e4c', label: '首个遮挡后' },
  unknown: { color: '#d99a31', label: '地形缺测，通视未知' },
}
export function sightSections(result: LineOfSightResult) {
  if (result.visible === null) return [{ kind: 'unknown' as const, samples: result.samples }]
  const index = result.first_obstruction
    ? result.samples.findIndex(sample => sample.distance_m === result.first_obstruction?.distance_m)
    : -1
  if (index < 1) return [{ kind: 'visible' as const, samples: result.samples }]
  return [
    { kind: 'visible' as const, samples: result.samples.slice(0, index + 1) },
    { kind: 'blocked' as const, samples: result.samples.slice(index) },
  ]
}

export function drawSightResult(viewer: Viewer, result: LineOfSightResult) {
  const entities: Entity[] = []
  const geometryInstances = sightSections(result).filter(section => section.samples.length >= 2).map(section => {
    const color = Color.fromCssColorString(sightKeys[section.kind].color)
    return new GeometryInstance({
      geometry: new PolylineGeometry({
        positions: section.samples.map(p => Cartesian3.fromDegrees(p.lon, p.lat, p.sight_m)),
        arcType: ArcType.NONE, width: 4, vertexFormat: PolylineColorAppearance.VERTEX_FORMAT,
      }),
      attributes: { color: ColorGeometryInstanceAttribute.fromColor(color) },
    })
  })
  // Keep the analytical line visible through the terrain without changing its
  // sampled positions or capturing the depth used by terrain picking.
  const primitive = geometryInstances.length ? viewer.scene.primitives.add(new Primitive({
    geometryInstances, asynchronous: false, allowPicking: false,
    appearance: new PolylineColorAppearance({ translucent: true, renderState: { depthTest: { enabled: false }, depthMask: false } }),
  })) : undefined
  const block = result.first_obstruction
  if (block && block.terrain_m !== null) {
    entities.push(viewer.entities.add({
      name: '首个遮挡点', position: Cartesian3.fromDegrees(block.lon, block.lat, block.terrain_m),
      point: { pixelSize: 12, color: Color.RED, outlineColor: Color.WHITE, outlineWidth: 2, disableDepthTestDistance: Infinity },
    }))
  }
  viewer.scene.requestRender()
  return { entities, dispose() {
    if (viewer.isDestroyed()) return
    for (const entity of entities) viewer.entities.remove(entity)
    if (primitive) viewer.scene.primitives.remove(primitive)
    viewer.scene.requestRender()
  } }
}
