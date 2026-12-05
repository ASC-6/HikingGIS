import { describe, expect, it } from 'vitest'
import { parseQueryCoordinates } from './terrainCoordinates'

describe('地形查询坐标', () => {
  it('接受数字控件返回的数字和有效零坐标', () => {
    expect(parseQueryCoordinates(0, 0)).toEqual([0, 0])
    expect(parseQueryCoordinates('114.25', '27.5')).toEqual([114.25, 27.5])
  })
  it('拒绝空值、非有限值和越界坐标', () => {
    expect(parseQueryCoordinates('', 1)).toBeNull()
    expect(parseQueryCoordinates(' ', 1)).toBeNull()
    expect(parseQueryCoordinates(Number.NaN, 0)).toBeNull()
    expect(parseQueryCoordinates(181, 0)).toBeNull()
    expect(parseQueryCoordinates(0, -91)).toBeNull()
  })
})
