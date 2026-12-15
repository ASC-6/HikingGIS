import { ArcType, Cartesian2, Cartesian3, Color, LabelStyle, PolylineDashMaterialProperty, type Entity, type Viewer } from 'cesium'
import type { ProfilePoint } from './api'

export type HeightPoint = [number, number, number]
export const REFERENCE_ROUTE_COLOR = '#6547a6'
export const PRIMARY_ROUTE_COLOR = '#EF438F'
export interface DrapedRoute {
  segments: Array<{ segment_index: number; coordinates: HeightPoint[] }>
  start: HeightPoint | null
  end: HeightPoint | null
}

export interface SceneRouteLine {
  runIndex: number
  firstVertexIndex: number
  coordinates: HeightPoint[]
  color?: string
}

export interface SceneRouteFeature {
  point: ProfilePoint
  coordinate: HeightPoint
  label: string
  labelBelow?: boolean
}

export type RoutePickTarget =
  | { kind: 'line'; line: SceneRouteLine; positions: Cartesian3[] }
  | { kind: 'feature'; point: ProfilePoint; label: string }

/** Owns route and endpoint entities without ever joining source or NoData breaks. */
export function createDrapedRouteLayer(viewer: Viewer, route: DrapedRoute, options: {
  reference?: boolean
  sections?: SceneRouteLine[]
  features?: SceneRouteFeature[]
} = {}) {
  const lines: Entity[] = []
  const featureEntities: Entity[] = []
  const targets = new Map<unknown, RoutePickTarget>()
  let start: Entity | undefined
  let end: Entity | undefined
  let disposed = false
  const valid = (p: HeightPoint) => p.length === 3 && p.every(Number.isFinite) && Math.abs(p[0]) <= 180 && Math.abs(p[1]) <= 90
  const position = (p: HeightPoint) => Cartesian3.fromDegrees(p[0], p[1], p[2])
  try {
    const sections: SceneRouteLine[] = options.sections ?? route.segments.map((segment, runIndex) => ({
      runIndex, firstVertexIndex: 0, coordinates: segment.coordinates,
    }))
    for (const section of sections) {
      if (!section.coordinates.length) continue
      if (!section.coordinates.every(valid)) throw new Error('路线坐标无效')
      const positions = section.coordinates.map(position)
      const color = Color.fromCssColorString(section.color ?? (options.reference ? REFERENCE_ROUTE_COLOR : PRIMARY_ROUTE_COLOR))
      const entity = viewer.entities.add(positions.length === 1
        ? { position: positions[0], point: { pixelSize: options.reference ? 7 : 9, color, outlineColor: Color.fromCssColorString('#101b28'), outlineWidth: 2 } }
        : { polyline: {
            positions, width: options.reference || section.color ? 4 : 5,
            material: options.reference ? new PolylineDashMaterialProperty({ color, dashLength: 14 }) : color,
            arcType: options.reference ? ArcType.GEODESIC : ArcType.NONE,
          } })
      lines.push(entity)
      targets.set(entity, { kind: 'line', line: section, positions })
    }
    if (route.start) {
      if (!valid(route.start)) throw new Error('起点坐标无效')
      start = viewer.entities.add({ position: position(route.start), point: { pixelSize: 11, color: Color.fromCssColorString('#42cf82'), outlineColor: Color.BLACK, outlineWidth: 2 } })
    }
    if (route.end) {
      if (!valid(route.end)) throw new Error('终点坐标无效')
      end = viewer.entities.add({ position: position(route.end), point: { pixelSize: 11, color: Color.fromCssColorString('#f34848'), outlineColor: Color.BLACK, outlineWidth: 2 } })
    }
    const first = lines[0]
    const last = lines.at(-1)
    if (start && first) {
      const target = targets.get(first)
      if (target?.kind === 'line') targets.set(start, { kind: 'line',
        line: { ...target.line, coordinates: [target.line.coordinates[0]] }, positions: [target.positions[0]],
      })
    }
    if (end && last) {
      const target = targets.get(last)
      if (target?.kind === 'line') {
        const lastIndex = target.positions.length - 1
        targets.set(end, { kind: 'line', line: { ...target.line, firstVertexIndex: target.line.firstVertexIndex + lastIndex,
          coordinates: [target.line.coordinates[lastIndex]],
        }, positions: [target.positions[lastIndex]] })
      }
    }
    for (const feature of options.features ?? []) {
      if (!valid(feature.coordinate)) throw new Error('路线特征点坐标无效')
      const entity = viewer.entities.add({ name: feature.label, position: position(feature.coordinate),
        point: {
          pixelSize: 9, color: Color.fromCssColorString('#f6f1d9'), outlineColor: Color.fromCssColorString('#243a31'),
          outlineWidth: 2, disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
        label: {
          text: feature.label, font: '14px sans-serif', pixelOffset: new Cartesian2(0, feature.labelBelow ? 16 : -16),
          fillColor: Color.WHITE, outlineColor: Color.fromCssColorString('#243a31'),
          outlineWidth: 3, style: LabelStyle.FILL_AND_OUTLINE, disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
      })
      featureEntities.push(entity)
      targets.set(entity, { kind: 'feature', point: feature.point, label: feature.label })
    }
  } catch (error) {
    for (const entity of [...lines, ...featureEntities]) viewer.entities.remove(entity)
    if (start) viewer.entities.remove(start)
    if (end) viewer.entities.remove(end)
    throw error
  }
  return {
    targetFor(entity: unknown) { return targets.get(entity) },
    setRouteVisible(value: boolean) { if (!disposed) { lines.forEach(entity => { entity.show = value }); viewer.scene.requestRender() } },
    setStartVisible(value: boolean) { if (!disposed && start) { start.show = value; viewer.scene.requestRender() } },
    setEndVisible(value: boolean) { if (!disposed && end) { end.show = value; viewer.scene.requestRender() } },
    setFeaturesVisible(value: boolean) { if (!disposed) { featureEntities.forEach(entity => { entity.show = value }); viewer.scene.requestRender() } },
    dispose() {
      if (disposed) return
      disposed = true
      targets.clear()
      if (!viewer.isDestroyed()) {
        for (const entity of [...lines, ...featureEntities]) viewer.entities.remove(entity)
        if (start) viewer.entities.remove(start)
        if (end) viewer.entities.remove(end)
        viewer.scene.requestRender()
      }
    },
  }
}
