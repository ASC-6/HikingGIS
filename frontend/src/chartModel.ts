import type { ProfilePoint } from './api'

export const SLOPE_COLORS = { uphill: '#E6A04D', level: '#58B8D5', downhill: '#69C49A' }
export function slopeColor(value: number) { return value >= 5 ? SLOPE_COLORS.uphill : value <= -5 ? SLOPE_COLORS.downhill : SLOPE_COLORS.level }
export function profileSegments(profile: ProfilePoint[]) {
  const groups = new Map<number, ProfilePoint[]>()
  for (const point of profile) {
    if (!groups.has(point.segment_index)) groups.set(point.segment_index, [])
    groups.get(point.segment_index)!.push(point)
  }
  return [...groups.values()]
}
export function slopeIntervals(profile: ProfilePoint[]) {
  return profile.flatMap((point, index) => {
    const previous = profile[index - 1]
    return previous && previous.segment_index === point.segment_index && previous.elevation_m !== null && point.elevation_m !== null && point.slope_pct !== null && point.distance_m > previous.distance_m
      ? [{ from: previous.distance_m / 1000, to: point.distance_m / 1000, point }] : []
  })
}
export function sameSample(a: ProfilePoint, b: ProfilePoint) {
  return a.segment_index === b.segment_index && a.distance_m === b.distance_m && a.lon === b.lon && a.lat === b.lat
}
