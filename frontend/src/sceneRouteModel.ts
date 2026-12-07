import { Cartographic, Ellipsoid, EllipsoidGeodesic } from 'cesium'
import type { LocalRoute, ProfilePoint } from './api'
import { profileSegments, slopeColor } from './chartModel'
import type { HeightPoint } from './drapedRouteLayer'

export const NO_SLOPE_COLOR = '#929b96'
const CHAINAGE_EPSILON_M = 0.001
const LEGACY_LENGTH_TOLERANCE_M = 0.02
const DEFAULT_DRAPE_SPACING_M = 15

export interface SceneRouteSourceRun {
  segment_index: number
  coordinates: HeightPoint[]
  segment_distances_m?: number[]
}

export interface SceneRouteRun {
  runIndex: number
  segmentIndex: number
  coordinates: HeightPoint[]
  segmentDistancesM?: number[]
  vertexProfiles: (ProfilePoint | undefined)[]
}

export interface SceneRouteMatch {
  coordinate: HeightPoint
  runIndex: number
  vertexIndex: number
}

/** Edge and vertex indices refer to the complete unsplit run. */
export type SceneRoutePickHint = number | { edgeIndex: number; fraction: number }

export interface SceneRouteModel {
  reference: boolean
  bounds: LocalRoute['bounds']
  runs: SceneRouteRun[]
  matchProfile(point: ProfilePoint): SceneRouteMatch | undefined
  profileFromRun(runIndex: number, longitude: number, latitude: number, hint?: SceneRoutePickHint): ProfilePoint | undefined
}

type LonLat = readonly [number, number, ...number[]]
interface RunProfiles { entries: ProfilePoint[]; distances: number[] }

function surfaceDistance(a: LonLat, b: LonLat, geodesic: EllipsoidGeodesic) {
  if (![a[0], a[1], b[0], b[1]].every(Number.isFinite) ||
    Math.max(Math.abs(a[0]), Math.abs(b[0])) > 180 || Math.max(Math.abs(a[1]), Math.abs(b[1])) > 90) return Infinity

  const start = Cartographic.fromDegrees(a[0], a[1])
  const end = Cartographic.fromDegrees(b[0], b[1])
  if (start.latitude === end.latitude && (start.longitude === end.longitude ||
    Math.abs(end.longitude - start.longitude) === 2 * Math.PI)) return 0
  // Cesium's inverse geodesic does not converge near antipodes.
  const dot = Math.sin(start.latitude) * Math.sin(end.latitude) +
    Math.cos(start.latitude) * Math.cos(end.latitude) * Math.cos(end.longitude - start.longitude)
  if (dot < Math.cos(Math.PI - 0.02)) return Infinity
  geodesic.setEndPoints(start, end)
  return geodesic.surfaceDistance
}

function cumulativeDistances(coordinates: HeightPoint[], geodesic: EllipsoidGeodesic) {
  return coordinates.reduce<number[]>((distances, coordinate, index) => {
    const previous = distances[index - 1]
    distances.push(index ? previous + surfaceDistance(coordinates[index - 1], coordinate, geodesic) : 0)
    return distances
  }, [])
}

function usableDistances(distances: number[] | undefined, length: number): distances is number[] {
  return !!distances && distances.length === length &&
    distances.every((value, index) => Number.isFinite(value) && value >= (distances[index - 1] ?? 0))
}

function profileChainage(point: ProfilePoint, segmentStart: number) {
  const explicitDistance = point.location?.segment_distance_m
  return typeof explicitDistance === 'number' && Number.isFinite(explicitDistance) && explicitDistance >= 0
    ? explicitDistance : point.distance_m - segmentStart
}

function lowerBound(distances: number[], target: number) {
  let first = 0
  let last = distances.length
  while (first < last) {
    const middle = (first + last) >>> 1
    if (distances[middle] < target) first = middle + 1
    else last = middle
  }
  return first
}

function nearestByChainageAndLocation(
  distances: number[], target: number, distanceAt: (index: number) => number, threshold: number,
) {
  const next = lowerBound(distances, target)
  if (next < distances.length && distances[next] === target && distanceAt(next) <= CHAINAGE_EPSILON_M) return next

  let match: number | undefined
  let best = threshold
  for (const index of [next - 1, next]) {
    if (index < 0 || index >= distances.length || Math.abs(distances[index] - target) > threshold) continue
    const distance = distanceAt(index)
    if (distance <= best && (match === undefined || distance < best - CHAINAGE_EPSILON_M ||
      Math.abs(distances[index] - target) < Math.abs(distances[match] - target) && Math.abs(distance - best) <= CHAINAGE_EPSILON_M)) {
      match = index
      best = distance
    }
  }
  return match
}

function profileSlice(profiles: RunProfiles, distances: number[]) {
  const from = lowerBound(profiles.distances, distances[0] - CHAINAGE_EPSILON_M)
  const to = lowerBound(profiles.distances, distances[distances.length - 1] + CHAINAGE_EPSILON_M)
  return { entries: profiles.entries.slice(from, to), distances: profiles.distances.slice(from, to) }
}

function legacyDistances(
  source: SceneRouteSourceRun, singleRun: boolean, original: LocalRoute['segments'][number] | undefined,
  profiles: RunProfiles | undefined, geodesic: EllipsoidGeodesic,
) {
  if (!singleRun || !original?.coordinates.length || !profiles?.distances.length) return undefined
  const end = source.coordinates.length - 1
  const lastOriginal = original.coordinates[original.coordinates.length - 1]
  if (surfaceDistance(source.coordinates[0], original.coordinates[0], geodesic) > CHAINAGE_EPSILON_M ||
    surfaceDistance(source.coordinates[end], lastOriginal, geodesic) > CHAINAGE_EPSILON_M) return undefined

  const distances = cumulativeDistances(source.coordinates, geodesic)
  const length = profiles.distances[profiles.distances.length - 1]
  return usableDistances(distances, source.coordinates.length) &&
    Math.abs(distances[end] - length) <= LEGACY_LENGTH_TOLERANCE_M ? distances : undefined
}

function pickChainage(
  run: SceneRouteRun, distances: number[], picked: LonLat, geodesic: EllipsoidGeodesic, hint?: SceneRoutePickHint,
) {
  if (typeof hint === 'number') return distances[hint]
  if (hint) {
    const { edgeIndex, fraction } = hint
    const start = distances[edgeIndex]
    const end = distances[edgeIndex + 1]
    return end !== undefined && fraction >= 0 && fraction <= 1 ? start + fraction * (end - start) : undefined
  }

  let nearest: number | undefined
  let bestDistance = Infinity
  run.coordinates.forEach((coordinate, index) => {
    const distance = surfaceDistance(picked, coordinate, geodesic)
    if (distance < bestDistance) {
      bestDistance = distance
      nearest = index
    }
  })
  return nearest === undefined ? undefined : distances[nearest]
}

/** Precompute by original segment and run. Each comparison is limited to
 * neighbouring samples in traversal order, including at an XY self crossing. */
export function createSceneRouteModel(
  route: Pick<LocalRoute, 'segments' | 'analysis' | 'bounds'>,
  drape?: { segments: SceneRouteSourceRun[]; spacing_m?: number },
): SceneRouteModel {
  const reference = drape === undefined
  const geodesic = new EllipsoidGeodesic(undefined, undefined, Ellipsoid.WGS84)
  const threshold = 2 * Math.max(route.analysis.parameters.spacing_m, drape?.spacing_m ?? DEFAULT_DRAPE_SPACING_M)
  const originalSegments = new Map(route.segments.map(segment => [segment.segment_index, segment]))
  const profiles = new Map<number, RunProfiles>()
  for (const group of profileSegments(route.analysis.profile)) {
    const segmentStart = group[0].distance_m
    const ordered = group.map(point => ({ point, distance: profileChainage(point, segmentStart) }))
      .filter(sample => Number.isFinite(sample.distance)).sort((a, b) => a.distance - b.distance)
    profiles.set(group[0].segment_index, { entries: ordered.map(sample => sample.point), distances: ordered.map(sample => sample.distance) })
  }

  const sources = (drape?.segments ?? route.segments.map((segment): SceneRouteSourceRun => ({
    segment_index: segment.segment_index,
    coordinates: segment.coordinates.map(([lon, lat]): HeightPoint => [lon, lat, 0]),
  }))).filter(source => source.coordinates.length)
  const runCounts = new Map<number, number>()
  for (const source of sources) runCounts.set(source.segment_index, (runCounts.get(source.segment_index) ?? 0) + 1)

  const bySegment = new Map<number, SceneRouteRun[]>()
  const profilesByRun: Array<RunProfiles | undefined> = []
  const runs = sources.map((source, runIndex): SceneRouteRun => {
    const { coordinates, segment_index: segmentIndex, segment_distances_m: suppliedDistances } = source
    const segmentProfiles = profiles.get(segmentIndex)
    const distances = reference ? cumulativeDistances(coordinates, geodesic)
      : suppliedDistances ?? legacyDistances(source, runCounts.get(segmentIndex) === 1, originalSegments.get(segmentIndex), segmentProfiles, geodesic)
    const segmentDistancesM = usableDistances(distances, coordinates.length) ? distances : undefined
    const local = segmentDistancesM && segmentProfiles && (reference ? segmentProfiles : profileSlice(segmentProfiles, segmentDistancesM))
    profilesByRun.push(local)
    const vertexProfiles = coordinates.map((coordinate, index) => {
      if (reference || !local || !segmentDistancesM) return undefined
      const match = nearestByChainageAndLocation(
        local.distances, segmentDistancesM[index],
        i => surfaceDistance(coordinate, [local.entries[i].lon, local.entries[i].lat], geodesic), threshold,
      )
      return match === undefined ? undefined : local.entries[match]
    })
    const run = { runIndex, segmentIndex, coordinates, segmentDistancesM, vertexProfiles }
    const segmentRuns = bySegment.get(segmentIndex)
    if (segmentRuns) segmentRuns.push(run)
    else bySegment.set(segmentIndex, [run])
    return run
  })

  return {
    reference, bounds: route.bounds, runs,
    matchProfile(point) {
      const segmentProfiles = profiles.get(point.segment_index)
      const segmentRuns = bySegment.get(point.segment_index)
      if (!segmentProfiles?.entries.length || !segmentRuns?.length) return undefined
      const chainage = profileChainage(point, segmentProfiles.entries[0].distance_m)
      if (!Number.isFinite(chainage)) return undefined
      const run = reference ? segmentRuns[0] : segmentRuns.find(candidate => {
        const distances = candidate.segmentDistancesM
        return distances && chainage >= distances[0] - CHAINAGE_EPSILON_M &&
          chainage <= distances[distances.length - 1] + CHAINAGE_EPSILON_M
      })
      if (!run) return undefined
      const distances = run.segmentDistancesM
      if (reference) {
        const vertexIndex = distances ? Math.min(lowerBound(distances, chainage), distances.length - 1) : 0
        return { coordinate: [point.lon, point.lat, 0], runIndex: run.runIndex, vertexIndex }
      }
      if (!distances) return undefined
      const vertexIndex = nearestByChainageAndLocation(
        distances, chainage, i => surfaceDistance([point.lon, point.lat], run.coordinates[i], geodesic), threshold,
      )
      return vertexIndex === undefined ? undefined : { coordinate: run.coordinates[vertexIndex], runIndex: run.runIndex, vertexIndex }
    },
    profileFromRun(runIndex, longitude, latitude, hint) {
      const run = runs[runIndex]
      const distances = run?.segmentDistancesM
      const local = profilesByRun[runIndex]
      if (!run || !distances || !local?.entries.length) return undefined
      const picked: LonLat = [longitude, latitude]
      const chainage = pickChainage(run, distances, picked, geodesic, hint)
      if (chainage === undefined || !Number.isFinite(chainage)) return undefined
      const match = nearestByChainageAndLocation(
        local.distances, chainage,
        index => surfaceDistance(picked, [local.entries[index].lon, local.entries[index].lat], geodesic), threshold,
      )
      return match === undefined ? undefined : local.entries[match]
    },
  }
}

export interface SlopeSection {
  color: string
  coordinates: HeightPoint[]
  firstVertexIndex: number
  lastVertexIndex: number
}

function edgeColor(run: SceneRouteRun, end: number) {
  const slope = run.vertexProfiles[end]?.slope_pct
  return typeof slope === 'number' && Number.isFinite(slope) ? slopeColor(slope) : NO_SLOPE_COLOR
}

/** An edge takes the GPS slope of its end vertex, as in the profile chart. */
export function buildSlopeSections(run: SceneRouteRun): SlopeSection[] {
  const last = run.coordinates.length - 1
  if (last < 0) return []
  if (last === 0) return [{ color: NO_SLOPE_COLOR, coordinates: run.coordinates, firstVertexIndex: 0, lastVertexIndex: 0 }]
  const sections: SlopeSection[] = []
  let start = 0
  let color = edgeColor(run, 1)
  for (let end = 1; end <= last; end++) {
    const nextColor = end < last ? edgeColor(run, end + 1) : undefined
    if (nextColor === color) continue
    sections.push({ color, coordinates: run.coordinates.slice(start, end + 1), firstVertexIndex: start, lastVertexIndex: end })
    start = end
    if (nextColor) color = nextColor
  }
  return sections
}
