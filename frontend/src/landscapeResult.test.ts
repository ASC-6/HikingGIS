import { describe, expect, it } from 'vitest'
import type { LandscapeInputSnapshot } from './api'
import { bindLandscapeCalculation, calculationUsesDraft, confirmedLandscapePayload, landcoverIdentityChanged, landscapeSourceChanged, type LandscapeDraft } from './landscapeResult'

const draft: LandscapeDraft = {
  datasetId: 'synthetic-dem', demSha: 'a'.repeat(64), parameters: {
    dataset_id: 'synthetic-dem', longitude: 0, latitude: 0, radius_m: 100, observer_height_m: 1.7, target_height_m: 0,
  },
}
const input: LandscapeInputSnapshot = {
  dataset_id: draft.datasetId, dem_sha256: draft.demSha, parameters: draft.parameters, kind: 'viewshed', algorithm: 'discrete-centre-line-v1',
}
const labels = { demLabel: '合成 DEM', observerLabel: '手动输入' }

describe('景观计算快照与二次确认', () => {
  it('返回时只绑定发起请求的参数；参数编辑后保留旧快照且不可确认保存', () => {
    const old = bindLandscapeCalculation('viewshed', input, draft, labels)!
    const edited = { ...draft, parameters: { ...draft.parameters, radius_m: 200 } }
    expect(old.input.parameters.radius_m).toBe(100)
    expect(calculationUsesDraft(old.input, edited)).toBe(false)
    expect(confirmedLandscapePayload(old, old, edited)).toBeNull()
    expect(bindLandscapeCalculation('viewshed', input, edited, labels)).toBeNull()
    const next = bindLandscapeCalculation('viewshed', { ...input, parameters: edited.parameters }, edited, labels)!
    expect(next).toBeTruthy()
    expect(confirmedLandscapePayload(old, next, edited)).toBeNull()
    expect(confirmedLandscapePayload(next, next, edited)).toMatchObject({ radius_m: 200, input_snapshot: next.input })
  })

  it('换数据或同 ID 哈希变化时作废确认；请求只发送已绑定参数与来源', () => {
    const item = bindLandscapeCalculation('viewshed', input, draft, labels)!
    expect(confirmedLandscapePayload(item, item, { ...draft, datasetId: 'other' })).toBeNull()
    expect(confirmedLandscapePayload(item, item, { ...draft, demSha: 'b'.repeat(64) })).toBeNull()
    expect(confirmedLandscapePayload(item, item, draft)).toEqual({ ...draft.parameters, kind: 'viewshed', input_snapshot: item.input })
  })

  it('走廊需要路线的来源和几何哈希，换路线、土地覆盖或缓冲即失配', () => {
    const fields = { dataset_id: 'synthetic-dem', track_id: 'route-a', buffer_m: 500 }
    const current = { ...draft, parameters: fields, coverId: 'cover-a', coverSha: 'b'.repeat(64) }
    const corridor = { ...input, kind: 'corridor' as const, parameters: fields,
      landcover_id: current.coverId, landcover_sha256: current.coverSha }
    expect(bindLandscapeCalculation('corridor', corridor, current, labels)).toBeNull()
    const item = bindLandscapeCalculation('corridor', { ...corridor, route_sha256: 'c'.repeat(64),
      route_geometry_sha256: 'd'.repeat(64) }, current, labels)!
    expect(item).toBeTruthy()
    expect(confirmedLandscapePayload(item, item, { ...current, parameters: { ...fields, track_id: 'route-b' } })).toBeNull()
    expect(confirmedLandscapePayload(item, item, { ...current, parameters: { ...fields, buffer_m: 1000 } })).toBeNull()
    expect(confirmedLandscapePayload(item, item, { ...current, coverSha: 'e'.repeat(64) })).toBeNull()
  })
})


describe('计算返回的来源核对', () => {
  it('同一 DEM ID 返回新哈希时要求刷新，旧快照不会被重新绑定', () => {
    const result = { dataset_id: draft.datasetId, source_sha256: draft.demSha, input_snapshot: input }
    expect(landscapeSourceChanged(result, draft)).toBe(false)
    const revised = 'b'.repeat(64)
    expect(landscapeSourceChanged({ ...result, source_sha256: revised }, draft)).toBe(true)
    expect(landscapeSourceChanged({ ...result, input_snapshot: { ...input, dem_sha256: revised } }, draft)).toBe(true)
    const old = bindLandscapeCalculation('viewshed', input, draft, labels)!
    const refreshed = { ...draft, demSha: revised }
    expect(confirmedLandscapePayload(old, old, refreshed)).toBeNull()
    const recalculated = bindLandscapeCalculation('viewshed', { ...input, dem_sha256: revised }, refreshed, labels)!
    expect(confirmedLandscapePayload(recalculated, recalculated, refreshed)?.input_snapshot.dem_sha256).toBe(revised)
    expect(old.input.dem_sha256).toBe(draft.demSha)
  })

  it('识别分类数据哈希变化，以及响应快照与分类元数据不一致', () => {
    const current = { dataset_id: 'cover', sha256: 'a'.repeat(64) }
    const revised = { ...current, sha256: 'b'.repeat(64) }
    expect(landcoverIdentityChanged(current, current)).toBe(false)
    expect(landcoverIdentityChanged(current, revised)).toBe(true)
    expect(landcoverIdentityChanged(current, undefined)).toBe(false)
    const expected = { ...draft, coverId: current.dataset_id, coverSha: current.sha256 }
    const corridor = { ...input, kind: 'corridor' as const, landcover_id: current.dataset_id, landcover_sha256: current.sha256 }
    const result = { dataset_id: draft.datasetId, source_sha256: draft.demSha, input_snapshot: corridor }
    expect(landscapeSourceChanged(result, expected)).toBe(false)
    expect(landscapeSourceChanged({ ...result, input_snapshot: { ...corridor, landcover_sha256: revised.sha256 } }, expected)).toBe(true)
  })
})
