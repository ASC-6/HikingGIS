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

/** Both modes consume identical intervals, signed values and linear axis domains.
 * Only the grid index/height changes; compact mode never normalizes the data. */
export function slopeChartModel(profile: ProfilePoint[], distanceKm: number, kind: 'slope' | 'combined') {
  const intervals = slopeIntervals(profile)
  const limit = Math.max(10, Math.ceil(intervals.reduce((max, s) => Math.max(max, Math.abs(s.point.slope_pct!)), 0) / 10) * 10)
  return {
    intervals,
    data: intervals.map(s => [s.from, s.to, s.point.slope_pct!] as [number, number, number]),
    axisIndex: kind === 'combined' ? 1 : 0,
    xMin: 0, xMax: distanceKm || 1, yMin: -limit, yMax: limit,
  }
}

export function describeSample(p: ProfilePoint) {
  const slope = p.slope_pct === null ? '不可用（段首或缺少连续有效高程）' : `${p.slope_pct.toFixed(2)} %`
  return `${(p.distance_m / 1000).toFixed(3)} km / 第 ${p.segment_index + 1} 段<br/>GPS 高程 ${p.elevation_m?.toFixed(1) ?? '不可用'} m<br/>坡度 ${slope}`
}

export const distanceAxisLabel = {
  color: '#566862', hideOverlap: true, showMinLabel: true, showMaxLabel: false,
  formatter: (value: number) => `${Number(value.toFixed(2))}`,
}

/** An x-only guide locates a sample without inventing a y/slope measurement. */
export function selectedDistanceGuide(point: ProfilePoint) {
  return { xAxis: point.distance_m / 1000, label: { show: false } }
}
