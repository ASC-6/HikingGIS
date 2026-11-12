import { describe, expect, it } from 'vitest'
import { profileSegments, slopeColor, slopeIntervals, sameSample } from './chartModel'
import type { ProfilePoint } from './api'
const p = (distance_m: number, segment_index: number, elevation_m: number | null, slope_pct: number | null): ProfilePoint => ({ distance_m, segment_index, elevation_m, slope_pct, lon: segment_index, lat: 0 })
describe('真实数值里程与坡度色带', () => {
  it('保留段末不等距区间与每段首点，不跨段或缺高程画色带', () => {
    const points = [p(0, 0, 100, null), p(20, 0, 101, 5), p(25, 0, 100, -20), p(25, 1, 300, null), p(45, 1, null, null), p(65, 1, 301, null)]
    expect(profileSegments(points).map(s => s.length)).toEqual([3, 3])
    expect(slopeIntervals(points).map(s => [s.from, s.to])).toEqual([[0, .02], [.02, .025]])
    expect(sameSample(points[2], points[3])).toBe(false)
  })
  it('±5% 边界与图例使用统一颜色', () => {
    expect(slopeColor(5)).toBe('#E6A04D')
    expect(slopeColor(-5)).toBe('#69C49A')
    expect(slopeColor(4.99)).toBe('#58B8D5')
  })
})
