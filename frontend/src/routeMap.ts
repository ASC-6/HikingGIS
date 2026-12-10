export interface MapBounds { west: number; south: number; east: number; north: number }
export interface MapView { x: number; y: number; w: number; h: number }

import type { ProfilePoint } from './api'

/** Test full containment; a nearby/partially overlapping track must not inherit this imagery. */
export function imageryContains(coverage: MapBounds, track: MapBounds): boolean {
  return track.west >= coverage.west && track.east <= coverage.east && track.south >= coverage.south && track.north <= coverage.north
}

/** Hit testing is in display pixels (not geographic metres). First choose a real segment,
 * then its nearest valid sample. Never bridge a GPX break or snap to another segment. */
export function pickTrackSample(
  segments: Array<{ segment_index: number; coordinates: Array<[number, number]> }>,
  profile: ProfilePoint[], project: (lon: number, lat: number) => [number, number],
  position: [number, number], tolerance = 14, preferredSegment?: number,
): ProfilePoint | null {
  let bestDistance = tolerance * tolerance
  let segmentIndex: number | null = null
  for (const segment of segments) {
    if (preferredSegment !== undefined && segment.segment_index !== preferredSegment) continue
    const points = segment.coordinates.map(([lon, lat]) => project(lon, lat))
    for (let i = 0; i < points.length; i++) {
      const a = points[i], b = points[i + 1] ?? a
      const dx = b[0] - a[0], dy = b[1] - a[1]
      const t = dx || dy ? Math.max(0, Math.min(1, ((position[0] - a[0]) * dx + (position[1] - a[1]) * dy) / (dx * dx + dy * dy))) : 0
      const distance = (a[0] + t * dx - position[0]) ** 2 + (a[1] + t * dy - position[1]) ** 2
      if (distance < bestDistance) { bestDistance = distance; segmentIndex = segment.segment_index }
    }
  }
  if (segmentIndex === null) return null
  let nearest: ProfilePoint | null = null
  let distance = Infinity
  for (const point of profile) {
    if (point.segment_index !== segmentIndex || point.elevation_m === null) continue
    const p = project(point.lon, point.lat)
    const delta = (p[0] - position[0]) ** 2 + (p[1] - position[1]) ** 2
    if (delta < distance) { nearest = point; distance = delta }
  }
  return nearest
}

/** Local equirectangular display aspect at the AOI centre. Input is WGS84 degrees. */
export function mapHeight(bounds: MapBounds, width = 1000): number {
  const radians = Math.PI / 180
  const latitude = (bounds.south + bounds.north) / 2 * radians
  const horizontal = (bounds.east - bounds.west) * Math.cos(latitude)
  const vertical = bounds.north - bounds.south
  return horizontal > 0 && vertical > 0 ? width * vertical / horizontal : width
}

export function zoomView(view: MapView, fullHeight: number, factor: number, anchorX = view.x + view.w / 2, anchorY = view.y + view.h / 2, minimumWidth = 125): MapView {
  const w = Math.max(minimumWidth, Math.min(1000, view.w * factor))
  const h = w * fullHeight / 1000
  const x = anchorX - (anchorX - view.x) * w / view.w
  const y = anchorY - (anchorY - view.y) * h / view.h
  return { x: Math.max(0, Math.min(1000 - w, x)), y: Math.max(0, Math.min(fullHeight - h, y)), w, h }
}

export function panView(view: MapView, fullHeight: number, deltaX: number, deltaY: number): MapView {
  return { ...view, x: Math.max(0, Math.min(1000 - view.w, view.x + deltaX)), y: Math.max(0, Math.min(fullHeight - view.h, view.y + deltaY)) }
}
