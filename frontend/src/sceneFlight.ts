import { Cartesian3, Cartographic, Matrix4, Transforms } from 'cesium'
import type { ProfilePoint } from './api'
import type { SceneRouteModel } from './sceneRouteModel'

export type FlightSpeed = 1 | 2 | 4
export const FLIGHT_BASE_SPEED_MPS = 20
const LOOK_DISTANCE_M = 35

interface FlightRun {
  runIndex: number
  segmentIndex: number
  start: number
  end: number
  segmentStart: number
  distances: number[]
  positions: Cartesian3[]
}

export function createFlightPath(model: SceneRouteModel, profile: ProfilePoint[]) {
  if (model.reference) return undefined
  const starts = new Map<number, number>()
  for (const point of profile) if (!starts.has(point.segment_index)) {
    starts.set(point.segment_index, point.location?.segment_start_m ?? point.distance_m)
  }
  const runs: FlightRun[] = []
  let total = 0
  for (const run of model.runs) {
    const distances = run.segmentDistancesM
    if (!distances || distances.length < 2) continue
    const length = distances[distances.length - 1] - distances[0]
    if (length <= 0) continue
    runs.push({
      runIndex: run.runIndex, segmentIndex: run.segmentIndex, start: total, end: total + length,
      segmentStart: starts.get(run.segmentIndex) ?? 0,
      distances, positions: run.coordinates.map(p => Cartesian3.fromDegrees(...p)),
    })
    total += length
  }
  return total > 0 ? { total, runs } : undefined
}

export type FlightPath = NonNullable<ReturnType<typeof createFlightPath>>

function interpolate(run: FlightRun, metres: number) {
  const distance = run.distances[0] + Math.max(0, Math.min(run.end - run.start, metres))
  let low = 0, high = run.distances.length - 1
  while (high - low > 1) {
    const mid = (high + low) >>> 1
    if (run.distances[mid] <= distance) low = mid
    else high = mid
  }
  const length = run.distances[high] - run.distances[low]
  const ratio = length > 0 ? Math.max(0, Math.min(1, (distance - run.distances[low]) / length)) : 0
  return { position: Cartesian3.lerp(run.positions[low], run.positions[high], ratio, new Cartesian3()),
    edgeIndex: low, fraction: ratio, distance }
}

export function flightFrame(path: FlightPath, metres: number) {
  const progress = Math.max(0, Math.min(path.total, metres))
  let low = 0, high = path.runs.length - 1
  while (low < high) {
    const middle = (low + high) >>> 1
    if (progress >= path.runs[middle].end) low = middle + 1
    else high = middle
  }
  const run = path.runs[low]
  const local = progress - run.start
  const frame = interpolate(run, local)
  const earlier = interpolate(run, local - LOOK_DISTANCE_M).position
  const later = interpolate(run, local + LOOK_DISTANCE_M).position
  const difference = Cartesian3.subtract(later, earlier, new Cartesian3())
  if (Cartesian3.magnitudeSquared(difference) < 1e-8) {
    Cartesian3.subtract(run.positions[frame.edgeIndex + 1], run.positions[frame.edgeIndex], difference)
  }
  const transform = Transforms.eastNorthUpToFixedFrame(frame.position)
  const enu = Matrix4.multiplyByPointAsVector(Matrix4.inverseTransformation(transform, new Matrix4()), difference, new Cartesian3())
  return { ...frame, runIndex: run.runIndex, segmentIndex: run.segmentIndex,
    profileDistance: run.segmentStart + frame.distance, heading: Math.atan2(enu.x, enu.y) }
}

export const FLIGHT_HEIGHTS = [80, 150, 250] as const
export type FlightHeight = (typeof FLIGHT_HEIGHTS)[number]
export const DEFAULT_FLIGHT_HEIGHT: FlightHeight = 150

/** Height settings change visually, never the GPX or the terrain model. */
export function easeFlightHeight(current: number, target: FlightHeight, seconds: number) {
  const limit = Math.max(0, Math.min(seconds, .1)) * 150
  return current + Math.max(-limit, Math.min(limit, target - current))
}

/** Follow from above another sample on this continuous draped run, not above an unmeasured point behind it. */
export function followFlightCamera(path: FlightPath, progress: number, height: number) {
  const cursor = flightFrame(path, progress)
  const run = path.runs.find(item => item.runIndex === cursor.runIndex)!
  const distance = Math.max(0, Math.min(run.end - run.start, progress - run.start))
  // Split the sight distance around the cursor, then shift the split at the run ends.
  const desired = height * .95
  const remaining = run.end - run.start - distance
  const trail = Math.min(distance, Math.max(height * .45, desired - remaining))
  const look = Math.min(remaining, Math.max(0, desired - trail))
  const anchor = interpolate(run, distance - trail).position
  const target = interpolate(run, distance + look).position
  const location = Cartographic.fromCartesian(anchor)
  const destination = Cartesian3.fromRadians(location.longitude, location.latitude, location.height + height)
  const transform = Matrix4.inverseTransformation(Transforms.eastNorthUpToFixedFrame(destination), new Matrix4())
  const offset = Matrix4.multiplyByPointAsVector(transform, Cartesian3.subtract(target, destination, new Cartesian3()), new Cartesian3())
  const horizontal = Math.hypot(offset.x, offset.y)
  return { destination, orientation: {
    heading: horizontal < Math.max(.01, height * .18) ? cursor.heading : Math.atan2(offset.x, offset.y),
    pitch: horizontal < Math.max(.01, height * .18) ? -.91 : Math.max(-1.05, Math.min(-.52, Math.atan2(offset.z, horizontal))),
    roll: 0,
  } }
}

export function advanceFlightDistance(distance: number, seconds: number, speed: FlightSpeed) {
  return distance + FLIGHT_BASE_SPEED_MPS * speed * seconds
}

export function flightDistanceForVertex(path: FlightPath, runIndex: number, vertexIndex: number) {
  const run = path.runs.find(item => item.runIndex === runIndex)
  if (!run || run.distances[vertexIndex] === undefined) return undefined
  // The last point can share the same play distance as the following run's start.
  // Keep seeks to that point in its own run.
  const distance = run.start + run.distances[vertexIndex] - run.distances[0]
  return distance >= run.end && run.end < path.total ? run.end - Math.min(.0001, (run.end - run.start) / 2) : distance
}
