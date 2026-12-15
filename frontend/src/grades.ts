import type { ProfilePoint } from './api'

export interface Clock {
  version: string
  total: number | null
  moving: number | null
  stopped: number | null
  coverage: number | null
  gap: number | null
  breaks: number
  reliable: boolean
  reasons: Record<string, number>
}
export type Stretch = { segment: number; from: number; to: number; length: number }
export function grades(points: ProfilePoint[], threshold: number) {
  let valid = 0, total = 0
  function direction(sign: number) {
    let weight = 0, sum = 0, steep = 0
    let run: Stretch | null = null, longest: Stretch | null = null
    for (let i = 1; i < points.length; i++) {
      const a = points[i-1], b = points[i]
      const m = b.distance_m - a.distance_m
      const same = a.segment_index === b.segment_index && m > 0
      if (same && sign === 1) total += m
      if (!same || b.gap || !Number.isFinite(a.elevation_m) || !Number.isFinite(b.elevation_m) ||
          b.slope_pct === null || !Number.isFinite(b.slope_pct)) {
        run = null
        continue
      }
      if (sign === 1) valid += m
      const g = sign * b.slope_pct
      if (g >= 5) { sum += m*g; weight += m }
      if (g <= threshold) { run = null; continue }
      steep += m
      run ??= { segment:b.segment_index, from:a.distance_m, to:b.distance_m, length:0 }
      run.to = b.distance_m
      run.length = run.to - run.from
      if (!longest || run.length > longest.length) longest = run
    }
    return { mean: weight ? sum/weight : null, steep, longest }
  }
  const up = direction(1), down = direction(-1)
  return { up, down, valid, coverage: total ? valid*100/total : null, complete: valid>0 && valid===total }
}
