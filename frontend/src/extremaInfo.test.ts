import { describe, expect, it } from 'vitest'
import { extremaInfo } from './extremaInfo'
import type { ProfilePoint } from './api'

const sample: ProfilePoint = { distance_m: 1234, segment_index: 2, elevation_m: 1900.25, lon: 114, lat: 27, slope_pct: 0 }
describe('processed extrema details', () => {
  it('keeps profile elevation, cumulative distance and original segment numbering', () => {
    expect(extremaInfo(sample).slice(0, 3)).toEqual([['GPS 海拔', '1900.3 m'], ['距起点', '1.234 km'], ['所在轨迹段', '第 3 段']])
  })
  it('never presents resampled longitude and latitude as original GPX coordinates', () => {
    expect(extremaInfo(sample).slice(3)).toEqual([['经度', '坐标不可用'], ['纬度', '坐标不可用']])
  })
  it('does not manufacture missing elevation, distance or segment', () => {
    expect(extremaInfo({ ...sample, elevation_m: null, distance_m: NaN, segment_index: -1 }).slice(0, 3).map(row => row[1])).toEqual(['不可用', '不可用', '暂无'])
  })
})
