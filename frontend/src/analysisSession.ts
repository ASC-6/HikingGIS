import { validLandscapeInput, type LandscapeTerrain, type LandscapeCorridor } from './api'
import { bindLandscapeCalculation, landscapeSourceChanged, type LandscapeDraft } from './landscapeResult'

export const terrainFields = {
  slope_deg: { title: '坡度', unit: '°' },
  aspect_deg: { title: '坡向', unit: '°' },
  hillshade: { title: '地形阴影', unit: '灰度' },
  relief_m: { title: '起伏度', unit: 'm' },
} as const
export type TerrainField = keyof typeof terrainFields
export function isTerrainField(field: string): field is TerrainField {
  return Object.hasOwn(terrainFields, field)
}
export interface AnalysisContext { track: string | null; dataset: string; hash: string }
export interface SharedAnalysis extends AnalysisContext {
  terrain?: LandscapeTerrain
  field: TerrainField
  showField: boolean
  corridor?: LandscapeCorridor
  width: number
  showCorridor: boolean
  last: 'terrain' | 'corridor'
}

export function analysisSession() {
  // One in-memory session for the current route only. Never serialize grids,
  // location data or a calculation to browser storage.
  let active: SharedAnalysis | undefined
  function match(ctx: AnalysisContext) {
    return active && active.track === ctx.track && active.dataset === ctx.dataset && active.hash === ctx.hash
      ? active : undefined
  }
  function bind(ctx: AnalysisContext) {
    if (!match(ctx)) active = { ...ctx, field: 'slope_deg', showField: false, width: 500, showCorridor: false, last: 'terrain' }
    return active!
  }
  return {
    bind, match,
    find(track: string | null) { return active?.track === track ? active : undefined },
    clear() { active = undefined },
  }
}
export const sharedAnalysis = analysisSession()

export async function verifiedResult<T extends LandscapeTerrain | LandscapeCorridor>(result: T | undefined, signal?: AbortSignal) {
  if (!result?.input_snapshot) return
  try { if (await validLandscapeInput(result.input_snapshot, signal)) return result }
  catch { signal?.throwIfAborted() }
}

export function factorBinding(result: LandscapeTerrain, ctx: AnalysisContext) {
  const draft: LandscapeDraft = { datasetId: ctx.dataset, demSha: ctx.hash, parameters: {
    dataset_id: ctx.dataset, relief_window_pixels: 3, hillshade_azimuth_deg: 315, hillshade_altitude_deg: 45,
  } }
  const binding = bindLandscapeCalculation('terrain', result.input_snapshot, draft, { demLabel: result.source })
  if (landscapeSourceChanged(result, draft) || !binding || binding.input.algorithm !== result.algorithm) {
    throw new Error('地形因子和当前 DEM 的来源或参数不一致，请刷新地形。')
  }
  return binding
}

export function corridorBinding(result: LandscapeCorridor, ctx: AnalysisContext, width: number) {
  const draft: LandscapeDraft = { datasetId: ctx.dataset, demSha: ctx.hash,
    parameters: { dataset_id: ctx.dataset, track_id: ctx.track ?? '', buffer_m: width },
    coverId: result.landcover?.dataset_id, coverSha: result.landcover?.sha256 }
  const binding = bindLandscapeCalculation('corridor', result.input_snapshot, draft,
    { demLabel: ctx.dataset, coverLabel: result.landcover?.source })
  if (!ctx.track || result.track_id !== ctx.track || result.landcover_statistics.buffer_m !== width ||
      landscapeSourceChanged(result, draft) || !binding || binding.input.algorithm !== result.algorithm) {
    throw new Error('走廊已过期，路线、分类、缓冲距离或 DEM 不一致。')
  }
  return binding
}
