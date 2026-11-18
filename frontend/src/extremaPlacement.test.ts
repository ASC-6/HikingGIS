import { describe, expect, it } from 'vitest'
import { extremaPlacement } from './extremaPlacement'

describe('extrema card placement', () => {
  const viewport = { left: 0, top: 0, right: 1000, bottom: 800 }
  const frame = { left: 100, top: 100, right: 900, bottom: 600 }
  for (const anchor of [{ x: 105, y: 300 }, { x: 895, y: 300 }, { x: 500, y: 105 }, { x: 500, y: 595 }]) {
    it(`constrains edge ${anchor.x},${anchor.y}`, () => {
      const p = extremaPlacement(frame, viewport, anchor, { x: 500, y: 300 }, { width: 160, height: 120 })!
      expect(p.x).toBeGreaterThanOrEqual(0); expect(p.x + 160).toBeLessThanOrEqual(1000)
      expect(p.y).toBeGreaterThanOrEqual(0); expect(p.y + 120).toBeLessThanOrEqual(800)
    })
  }
  it('avoids a nearby other point where possible', () => {
    const p = extremaPlacement(frame, viewport, { x: 450, y: 300 }, { x: 460, y: 300 }, { width: 120, height: 100 })!
    expect(p.fallback).toBe(false)
    expect(p.x > 474 || p.x + 120 < 446 || p.y > 314 || p.y + 100 < 286).toBe(true)
  })
  it('uses fallback for insufficient space and safely rejects invalid values', () => {
    expect(extremaPlacement({ left: 0, top: 0, right: 300, bottom: 100 }, viewport, { x: 100, y: 50 }, { x: 110, y: 50 }, { width: 280, height: 200 })?.fallback).toBe(true)
    expect(extremaPlacement(frame, viewport, { x: NaN, y: 0 }, undefined, { width: 1, height: 1 })).toBeNull()
    expect(extremaPlacement(frame, viewport, { x: 400, y: 300 }, undefined, { width: 1200, height: 900 })?.fallback).toBe(true)
  })
  it('recomputes on a changed chart size', () => {
    const a = extremaPlacement(frame, viewport, { x: 400, y: 300 }, undefined, { width: 200, height: 150 })!
    const b = extremaPlacement({ ...frame, right: 420 }, viewport, { x: 400, y: 300 }, undefined, { width: 200, height: 150 })!
    expect(a.x).not.toEqual(b.x)
  })
})
