import { describe, expect, it } from 'vitest'
import { comparisonDifference } from './routeComparison'

describe('route comparison display contract', () => {
  it('computes B minus A before applying display precision', () => {
    const a = 1004.9
    const b = 1005.1
    expect((a / 1000).toFixed(2)).toBe('1.00')
    expect((b / 1000).toFixed(2)).toBe('1.01')
    expect(comparisonDifference(a, b)).toBeCloseTo(0.2)
    expect(((comparisonDifference(a, b) ?? NaN) / 1000).toFixed(2)).toBe('0.00')
    expect(comparisonDifference(b, a)).toBeCloseTo(-0.2)
  })
  it('distinguishes missing data, non-finite data, and equal values', () => {
    expect(comparisonDifference(null, 10)).toBeNull()
    expect(comparisonDifference(10, Number.NaN)).toBeNull()
    expect(comparisonDifference(10, 10)).toBe(0)
  })
})
