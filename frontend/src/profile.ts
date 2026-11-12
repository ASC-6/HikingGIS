import type { ProfilePoint } from './api'

/** Profile distances are cumulative and sorted; return the closest sample. */
export function nearestProfilePoint(points: ProfilePoint[], distanceM: number): ProfilePoint | undefined {
  if (!points.length || !Number.isFinite(distanceM)) return undefined
  let low = 0
  let high = points.length
  while (low < high) {
    const middle = (low + high) >>> 1
    if (points[middle].distance_m < distanceM) low = middle + 1
    else high = middle
  }
  if (low === 0) return points[0]
  if (low === points.length) return points[points.length - 1]
  return distanceM - points[low - 1].distance_m <= points[low].distance_m - distanceM
    ? points[low - 1]
    : points[low]
}

export function profileDistanceRange(distanceM: number): { min: number; max: number } {
  return { min: 0, max: Math.max(0, distanceM) }
}
