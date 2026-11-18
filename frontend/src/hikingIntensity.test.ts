import { describe, expect, it } from 'vitest'
import { hikingIntensity, intensityPosition } from './hikingIntensity'

describe('徒步强度使用km及未舍入指数分级', () => {
  it.each([[1000, 5000, 15, '轻松'], [0, 20000, 20, '中等强度'], [5000, 20000, 70, '高强度'], [0, 19999, 19.999, '轻松'], [0, 69999, 69.999, '中等强度'], [0, 0, 0, '轻松']])('换算 %s m爬升 / %s m里程', (ascent, distance, index, level) => {
    expect(hikingIntensity(Number(ascent), Number(distance))).toMatchObject({ index, level })
  })
  it.each([null, undefined, NaN, Infinity, -1])('拒绝缺失和非法输入 %s', value => {
    expect(hikingIntensity(value, 1000)).toBeNull()
    expect(hikingIntensity(1000, value)).toBeNull()
  })
})

describe('等级色带映射', () => {
  it('对齐20和70阈值，高强度无有限上限', () => {
    expect(intensityPosition(0)).toBe(0)
    expect(intensityPosition(20)).toBeCloseTo(1 / 3)
    expect(intensityPosition(70)).toBeCloseTo(2 / 3)
    expect(intensityPosition(1000)).toBeGreaterThan(intensityPosition(100)!)
    expect(intensityPosition(1000)).toBeLessThan(1)
    expect(intensityPosition(NaN)).toBeNull()
  })
})
