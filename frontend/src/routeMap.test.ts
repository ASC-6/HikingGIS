import { describe, expect, it } from 'vitest'
import { mapHeight, panView, zoomView, imageryContains, pickTrackSample } from './routeMap'

describe('二维地图视图', () => {
  it('按研究区中心纬度修正经度显示比例', () => {
    const height = mapHeight({ west: 114.14, east: 114.19, south: 27.44, north: 27.48 })
    expect(height).toBeGreaterThan(850)
    expect(height).toBeLessThan(950)
  })

  it('缩放保持锚点，平移不越出影像', () => {
    const start = { x: 0, y: 0, w: 1000, h: 900 }
    const zoomed = zoomView(start, 900, 0.5, 600, 300)
    expect(zoomed).toEqual({ x: 300, y: 150, w: 500, h: 450 })
    expect(panView(zoomed, 900, 999, -999)).toEqual({ x: 500, y: 0, w: 500, h: 450 })
    expect(zoomView(start, 900, 2)).toEqual(start)
  })

  it('只有完全在影像真实边界内的轨迹才叠加', () => {
    const image = { west: 114, east: 115, south: 27, north: 28 }
    expect(imageryContains(image, { west: 114.1, east: 114.9, south: 27.1, north: 27.9 })).toBe(true)
    expect(imageryContains(image, { west: 114.1, east: 116, south: 27.1, north: 27.9 })).toBe(false)
    expect(imageryContains(image, { west: 116, east: 117, south: 40, north: 41 })).toBe(false)
  })

  it('先定位实际线段，再关联该段有效样点，不连接分段空隙', () => {
    const segments = [{ segment_index: 0, coordinates: [[0, 0], [100, 0]] as Array<[number, number]> }, { segment_index: 1, coordinates: [[200, 0], [300, 0]] as Array<[number, number]> }]
    const profile = [0, 100, 200, 300].map((lon, i) => ({ lon, lat: 0, segment_index: i < 2 ? 0 : 1, distance_m: i < 2 ? lon : lon - 100, elevation_m: i === 2 ? null : 100, slope_pct: null }))
    const project = (lon: number, lat: number): [number, number] => [lon, lat]
    expect(pickTrackSample(segments, profile, project, [150, 0])).toBeNull()
    expect(pickTrackSample(segments, profile, project, [200, 0])?.lon).toBe(300)
    expect(pickTrackSample(segments, profile, project, [99, 3])?.segment_index).toBe(0)
  })

  it('重叠轨迹按用户命中的分段关联；缺高程段不跳到另一段', () => {
    const segments = [0, 1].map(segment_index => ({ segment_index, coordinates: [[0, 0], [100, 0]] as Array<[number, number]> }))
    const profile = [0, 1].map(segment_index => ({ lon: 50, lat: 0, segment_index, distance_m: 50, elevation_m: segment_index ? null : 10, slope_pct: null }))
    expect(pickTrackSample(segments, profile, (a, b) => [a, b], [50, 0], 14, 1)).toBeNull()
  })
})
