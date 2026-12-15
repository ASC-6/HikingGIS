import { describe, expect, it } from 'vitest'
import type { LocalRoute, ProfilePoint } from './api'
import { SLOPE_COLORS } from './chartModel'
import type { HeightPoint } from './drapedRouteLayer'
import { buildSlopeSections, createSceneRouteModel, NO_SLOPE_COLOR } from './sceneRouteModel'

const longitude = (metres: number) => metres / 111319.490793274
const position = (metres: number, height = 0): HeightPoint => [longitude(metres), 0, height]
const sample = (distance_m: number, x: number, segment_index = 0, slope_pct: number | null = 0): ProfilePoint => ({
  distance_m, lon: longitude(x), lat: 0, segment_index, slope_pct, elevation_m: 850,
})

function route(segments: LocalRoute['segments'], profile: ProfilePoint[]) {
  return {
    segments, bounds: { west: 0, south: 0, east: longitude(240), north: 0 },
    analysis: { profile, parameters: { spacing_m: 20 } } as LocalRoute['analysis'],
  }
}

describe('三维路线与剖面匹配', () => {
  it('按原始段、段内里程和沿线最近测地距离双向匹配，保留零米 DEM 高程', () => {
    const otherSegment = sample(0, 20, 0)
    const target = sample(20, 21, 1)
    const model = createSceneRouteModel(route([], [otherSegment, sample(0, 0, 1), target]), {
      spacing_m: 15,
      segments: [{
        segment_index: 1, segment_distances_m: [0, 18, 25],
        coordinates: [position(0, 65), position(19), position(25, 105)],
      }],
    })
    expect(model.matchProfile(target)).toEqual({ coordinate: position(19), runIndex: 0, vertexIndex: 1 })
    expect(model.matchProfile(otherSegment)).toBeUndefined()
    expect(model.profileFromRun(0, longitude(19), 0, 1)).toBe(target)
    expect(model.profileFromRun(0, longitude(190), 0, 1)).toBeUndefined()
  })

  it('陡坡吸附同时返回 DEM 顶点的 XY 与高程，缺口内不借取相邻高度', () => {
    const target = sample(20, 20)
    const gap = sample(40, 40)
    const snapped: HeightPoint = [longitude(15), longitude(2), 360]
    const model = createSceneRouteModel(route([], [sample(0, 0), target, gap, sample(60, 60)]), {
      spacing_m: 15,
      segments: [
        { segment_index: 0, segment_distances_m: [0, 15, 28], coordinates: [position(0, 120), snapped, position(28, 730)] },
        { segment_index: 0, segment_distances_m: [50, 65], coordinates: [position(50, 900), position(65, 1030)] },
      ],
    })
    const match = model.matchProfile(target)
    expect(match?.coordinate).toBe(snapped)
    expect(match?.coordinate).not.toEqual([target.lon, target.lat, snapped[2]])
    expect(model.profileFromRun(0, snapped[0], snapped[1], 1)).toBe(target)
    expect(model.matchProfile(gap)).toBeUndefined()
  })

  it('在同一段的 NoData 间隙内拒绝借用临近高度或剖面点', () => {
    const gap = sample(20, 20)
    const start = sample(0, 0)
    const far = sample(40, 40)
    const model = createSceneRouteModel(route([], [start, gap, far]), {
      spacing_m: 15,
      segments: [
        { segment_index: 0, segment_distances_m: [0, 18], coordinates: [position(0), position(18)] },
        { segment_index: 0, segment_distances_m: [22, 40], coordinates: [position(22), position(40)] },
      ],
    })
    expect(model.matchProfile(gap)).toBeUndefined()
    expect(model.profileFromRun(0, longitude(18), 0, 1)).toBe(start)
    expect(model.profileFromRun(1, longitude(22), 0, 0)).toBe(far)
    expect(model.runs.map(run => run.vertexProfiles)).toEqual([[start, start], [far, far]])
  })

  it('用已拾取的边在自交处定位走过的那一支', () => {
    const firstVisit = sample(20, 20, 0, 15)
    const secondVisit = sample(80, 20, 0, -12)
    const shape = [position(0), position(20, 8), position(50), position(20, 29), position(0)]
    const model = createSceneRouteModel(
      route([], [sample(0, 0), firstVisit, sample(50, 50), secondVisit, sample(100, 0)]),
      { spacing_m: 15, segments: [{ segment_index: 0, segment_distances_m: [0, 20, 50, 80, 100], coordinates: shape }] },
    )
    expect(model.matchProfile(firstVisit)?.coordinate[2]).toBe(8)
    expect(model.matchProfile(secondVisit)?.coordinate[2]).toBe(29)
    expect(model.profileFromRun(0, longitude(20), 0, { edgeIndex: 2, fraction: 1 })).toBe(secondVisit)
    expect(model.runs[0].vertexProfiles.slice(1, 4)).toEqual([firstVisit, sample(50, 50), secondVisit])
  })

  it('旧贴地结果只在首尾和长度可核对时重建单个连续 run 的里程', () => {
    const middle = sample(20, 20)
    const source = route([{ segment_index: 0, coordinates: [[0, 0], [longitude(40), 0]] }],
      [sample(0, 0), middle, sample(40, 40)])
    const single = createSceneRouteModel(source, {
      segments: [{ segment_index: 0, coordinates: [position(0), position(20, 12), position(40)] }],
    })
    expect(single.matchProfile(middle)?.coordinate[2]).toBe(12)
    const split = createSceneRouteModel(source, {
      segments: [
        { segment_index: 0, coordinates: [position(0), position(20)] },
        { segment_index: 0, coordinates: [position(30), position(40)] },
      ],
    })
    expect(split.runs).toHaveLength(2)
    expect(split.matchProfile(middle)).toBeUndefined()
    expect(split.profileFromRun(0, longitude(20), 0, 1)).toBeUndefined()
  })

  it('无 DEM 时保留路线范围与原始段，在参考线上联动长边内部和单点段', () => {
    const middle = sample(100, 100, 0, null)
    const singleton = sample(200, 220, 2, null)
    const source = route([
      { segment_index: 0, coordinates: [[0, 0], [longitude(200), 0]] },
      { segment_index: 1, coordinates: [] },
      { segment_index: 2, coordinates: [[longitude(220), 0]] },
    ], [sample(0, 0), middle, sample(200, 200), singleton])
    const model = createSceneRouteModel(source)
    expect(model.reference).toBe(true)
    expect(model.bounds).toEqual(source.bounds)
    expect(model.runs.map(run => run.segmentIndex)).toEqual([0, 2])
    expect(model.runs[0].coordinates).toEqual([position(0), position(200)])
    expect(model.matchProfile(middle)?.coordinate).toEqual(position(100))
    expect(model.profileFromRun(0, longitude(100), 0, { edgeIndex: 0, fraction: .5 })).toBe(middle)
    expect(model.profileFromRun(1, longitude(220), 0, 0)).toBe(singleton)
  })

  it('保留有效 GPS 位置的 null 坡度，排除超出阈值的 DEM 匹配', () => {
    const unknown = { ...sample(20, 20, 0, null), elevation_m: null }
    const invalid = sample(40, 400)
    const model = createSceneRouteModel(route([], [unknown, invalid]), {
      spacing_m: 15,
      segments: [{ segment_index: 0, segment_distances_m: [20, 40], coordinates: [position(20, 30), position(40)] }],
    })
    // The first profile sample ordinarily starts at zero segment metres.
    // Supply a starting sample for legacy profiles to establish that distance.
    const withAnchor = createSceneRouteModel(route([], [sample(0, 0), unknown, invalid]), {
      spacing_m: 15,
      segments: [{ segment_index: 0, segment_distances_m: [20, 40], coordinates: [position(20, 30), position(40)] }],
    })
    expect(model.matchProfile(unknown)).toBeUndefined()
    expect(withAnchor.matchProfile(unknown)?.coordinate[2]).toBe(30)
    expect(withAnchor.matchProfile(invalid)).toBeUndefined()
  })
})

describe('三维坡度切分', () => {
  it('边终点决定颜色，连续同色合并，边界只共享一个顶点且不同 run 独立', () => {
    const profile = [null, 5, 7, null, -5, 0].map((slope, index) => sample(index * 20, index * 20, 0, slope))
    const model = createSceneRouteModel(route([], [...profile, sample(120, 120, 2)]), {
      spacing_m: 15,
      segments: [
        { segment_index: 0, segment_distances_m: [0, 20, 40, 60, 80, 100], coordinates: profile.map((_, i) => position(i * 20)) },
        { segment_index: 0, segment_distances_m: [110, 115], coordinates: [position(110), position(115)] },
        { segment_index: 2, segment_distances_m: [0], coordinates: [position(120)] },
      ],
    })
    expect(buildSlopeSections(model.runs[0]).map(section => [section.color, section.firstVertexIndex, section.lastVertexIndex]))
      .toEqual([[SLOPE_COLORS.uphill, 0, 2], [NO_SLOPE_COLOR, 2, 3], [SLOPE_COLORS.downhill, 3, 4], [SLOPE_COLORS.level, 4, 5]])
    const sections = buildSlopeSections(model.runs[0])
    expect(sections[0].coordinates.at(-1)).toBe(sections[1].coordinates[0])
    expect(buildSlopeSections(model.runs[1])).toEqual([{
      color: NO_SLOPE_COLOR, firstVertexIndex: 0, lastVertexIndex: 1, coordinates: [position(110), position(115)],
    }])
    expect(buildSlopeSections(model.runs[2])).toEqual([{
      color: NO_SLOPE_COLOR, firstVertexIndex: 0, lastVertexIndex: 0, coordinates: [position(120)],
    }])
  })
})
