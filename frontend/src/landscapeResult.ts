import type { LandscapeInputSnapshot, LandscapeLandcover, LandscapeOperation } from './api'

export interface LandscapeDraft {
  datasetId: string
  demSha: string
  parameters: Record<string, string | number>
  coverId?: string
  coverSha?: string
}

export interface LandscapeCalculation {
  input: LandscapeInputSnapshot
  demLabel: string
  finishedAt: string
  observerLabel?: string
  routeLabel?: string
  coverLabel?: string
}

export function landcoverIdentityChanged(
  current: { dataset_id?: string; sha256?: string } | null | undefined,
  received: { dataset_id?: string; sha256?: string } | null | undefined,
) {
  return !!received && ((received.dataset_id !== undefined && received.dataset_id !== current?.dataset_id) ||
    (received.sha256 !== undefined && received.sha256 !== current?.sha256))
}

export function landscapeSourceChanged(result: {
  dataset_id: string
  source_sha256: string
  input_snapshot?: LandscapeInputSnapshot | null
  landcover?: LandscapeLandcover
}, draft: LandscapeDraft) {
  const input = result.input_snapshot
  if (result.dataset_id !== draft.datasetId || result.source_sha256 !== draft.demSha ||
    (input && (input.dataset_id !== draft.datasetId || input.dem_sha256 !== draft.demSha))) return true

  const expectedCover = { dataset_id: draft.coverId, sha256: draft.coverSha }
  return landcoverIdentityChanged(expectedCover, result.landcover) ||
    landcoverIdentityChanged(expectedCover, { dataset_id: input?.landcover_id, sha256: input?.landcover_sha256 })
}

export function calculationUsesDraft(input: LandscapeInputSnapshot, draft: LandscapeDraft | null) {
  return !!draft && input.dataset_id === draft.datasetId && input.dem_sha256 === draft.demSha &&
    Object.entries(draft.parameters).every(([key, value]) => input.parameters[key] === value) &&
    (input.kind !== 'corridor' || (input.landcover_id === draft.coverId && input.landcover_sha256 === draft.coverSha))
}

export function bindLandscapeCalculation(kind: LandscapeOperation, input: LandscapeInputSnapshot | null | undefined,
  draft: LandscapeDraft, labels: Omit<LandscapeCalculation, 'input' | 'finishedAt'>): LandscapeCalculation | null {
  if (!input || input.kind !== kind || !input.algorithm || !calculationUsesDraft(input, draft) ||
    (kind === 'corridor' && (!input.route_sha256 || !input.route_geometry_sha256 || !input.landcover_sha256 || !input.landcover_id))) return null
  return { ...labels, finishedAt: new Date().toLocaleString('zh-CN'),
    input: { ...input, parameters: { ...input.parameters } } }
}

export function confirmedLandscapePayload(confirmed: LandscapeCalculation, current: LandscapeCalculation | null | undefined,
  draft: LandscapeDraft | null) {
  if (confirmed !== current || !calculationUsesDraft(confirmed.input, draft)) return null
  return { ...confirmed.input.parameters, kind: confirmed.input.kind, input_snapshot: confirmed.input }
}
