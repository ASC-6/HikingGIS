import { describe, expect, it } from 'vitest'
import { nearestProfilePoint, profileDistanceRange } from './profile'
import type { ProfilePoint } from './api'

const point = (distance_m: number): ProfilePoint => ({ distance_m, segment_index: 0, lat: 0, lon: 0, elevation_m: 100, slope_pct: 0 })

describe('剖面距离与定位', () => {
  it('横轴终点是实际线路长度', () => {
    expect(profileDistanceRange(20497.27)).toEqual({ min: 0, max: 20497.27 })
  })

  it('按横轴位置找到最近采样点并约束在首尾', () => {
    const points = [point(0), point(20), point(40)]
    expect(nearestProfilePoint(points, 26)?.distance_m).toBe(20)
    expect(nearestProfilePoint(points, -10)?.distance_m).toBe(0)
    expect(nearestProfilePoint(points, 99)?.distance_m).toBe(40)
  })

  it('空剖面没有定位点', () => {
    expect(nearestProfilePoint([], 10)).toBeUndefined()
  })
})
