import { describe, expect, it } from 'vitest'
import { profileSegments, slopeColor, slopeIntervals, sameSample, slopeChartModel, describeSample, distanceAxisLabel, selectedDistanceGuide } from './chartModel'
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
  it('两种模式同段同里程使用完全相同的坡度值、区间和分类，不改变输入', () => {
    const points = [p(0, 0, 100, null), p(20, 0, 101, 5), p(25, 0, 100, -5), p(45, 0, 100, 0),
      p(45, 1, 200, null), p(65, 1, null, null), p(85, 1, 201, null), p(100, 1, 201.1, 4.99)]
    const before = JSON.stringify(points)
    const combined = slopeChartModel(points, .1, 'combined')
    const slope = slopeChartModel(points, .1, 'slope')
    expect(combined.data).toEqual([[0, .02, 5], [.02, .025, -5], [.025, .045, 0], [.085, .1, 4.99]])
    expect(combined.data).toEqual(slope.data)
    const identities = (m: typeof slope) => m.intervals.map(s => [s.point.segment_index, s.to, s.point.slope_pct, slopeColor(s.point.slope_pct!), describeSample(s.point)])
    expect(identities(combined)).toEqual(identities(slope))
    expect(JSON.stringify(points)).toBe(before)
  })
  it('共享含零点的正负线性范围，紧凑图仅改变物理高度而非数值尺度', () => {
    const points = [p(0, 0, 100, null), p(20, 0, 110, 95.64), p(25, 0, 100, -50)]
    const a = slopeChartModel(points, 20.49727, 'combined'), b = slopeChartModel(points, 20.49727, 'slope')
    expect([a.xMin, a.xMax, a.yMin, a.yMax]).toEqual([0, 20.49727, -100, 100])
    expect([b.xMin, b.xMax, b.yMin, b.yMax]).toEqual([a.xMin, a.xMax, a.yMin, a.yMax])
    expect(a.data.map(d => (d[2] - a.yMin) / (a.yMax - a.yMin))).toEqual(b.data.map(d => (d[2] - b.yMin) / (b.yMax - b.yMin)))
    expect(distanceAxisLabel.hideOverlap).toBe(true)
    expect(distanceAxisLabel.showMaxLabel).toBe(false)
    expect(slopeChartModel([], 0, 'combined').data).toEqual([])
  })
  it('段首极值用独立里程标记定位，不生成虚假零坡度区间', () => {
    const first = p(2000, 3, 100, null)
    const next = p(2020, 3, 101, 5)
    const before = slopeChartModel([first, next], 2.02, 'slope').data
    const guide = selectedDistanceGuide(first)
    expect(guide).toEqual({ xAxis: 2, label: { show: false } })
    expect(guide).not.toHaveProperty('yAxis')
    expect(describeSample(first)).toContain('坡度 不可用')
    expect(describeSample(first)).toContain('第 4 段')
    expect(slopeChartModel([first, next], 2.02, 'slope').data).toEqual(before)
    expect(slopeChartModel([first], 2, 'slope').data).toEqual([])
  })
})
