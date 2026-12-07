import { describe, expect, it } from 'vitest'
import type { SceneLandscapeResult } from './api'
import { sceneViewshedColor } from './landscapeLayers'
import { corridorRings, landscapeOverlayIssue } from './sceneLandscape'

describe('三维景观叠加', () => {
  const viewshed = { kind: 'viewshed', result: { dataset_id: 'a', source_sha256: 'hash' } } as SceneLandscapeResult
  it('叠加前核对 DEM ID、哈希和分块限制', () => {
    expect(landscapeOverlayIssue(viewshed, 'b', 'hash', null, false)).toMatch('另一份 DEM')
    expect(landscapeOverlayIssue(viewshed, 'a', 'old', null, false)).toMatch('另一份 DEM')
    expect(landscapeOverlayIssue(viewshed, 'a', 'hash', null, true)).toMatch('分块 DEM')
    expect(landscapeOverlayIssue(viewshed, 'a', 'hash', null, false)).toBeNull()
    const corridor = { kind: 'corridor', result: { dataset_id: 'a', source_sha256: 'hash', track_id: 'other' } } as SceneLandscapeResult
    expect(landscapeOverlayIssue(corridor, 'a', 'hash', 'active', false)).toMatch('另一条路线')
  })
  it('将四种视域编码区分为绿、灰、未知、透明', () => {
    expect([1, 0, -2, -1].map(sceneViewshedColor)).toEqual([[47, 156, 102], [108, 112, 119], [224, 166, 59], null])
  })
  it('保留多边形所有部件及内环', () => {
    const a: [number, number][] = [[1, 1], [2, 1], [2, 2], [1, 1]]
    const b: [number, number][] = [[3, 3], [4, 3], [4, 4], [3, 3]]
    expect(corridorRings({ type: 'MultiPolygon', coordinates: [[a, a], [b]] })).toEqual([a, a, b])
    expect(() => corridorRings({ type: 'Polygon', coordinates: [[]] })).toThrow('有效')
  })
})
