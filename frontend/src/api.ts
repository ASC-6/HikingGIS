export interface SlopeSummary { uphill_pct: number; level_pct: number; downhill_pct: number; max_uphill_point: ProfilePoint | null; max_downhill_point: ProfilePoint | null; uphill_m: number; level_m: number; downhill_m: number; mean_abs_slope_pct: number | null; max_abs_slope_pct: number | null; slope_covered_m: number }
export interface ImportResult { track_id: string; segments: number; point_count: number; warnings: string[]; bounds: { west: number; south: number; east: number; north: number } }
export type TrackGeometry = { type: 'LineString'; coordinates: Array<[number, number, number?]> } | { type: 'Point'; coordinates: [number, number, number?] } | null
export interface Track { track_id: string; type: 'FeatureCollection'; features: Array<{ type: 'Feature'; properties: { segment_index: number; point_count: number }; geometry: TrackGeometry }>; metadata: { name: string; start_time: string | null; end_time: string | null; bounds: LocalRoute['bounds']; waypoints: LocalRoute['waypoints']; point_count: number; segment_count: number; warnings: string[] } }
export interface ProfileLocation { method: 'original_point' | 'geodesic_interpolation'; segment_index: number; left_point_index: number; right_point_index: number; fraction: number; segment_distance_m: number; segment_start_m: number; segment_end_m: number; left_distance_m: number; right_distance_m: number }
export interface ProfilePoint { distance_m: number; segment_index: number; lat: number; lon: number; elevation_m: number | null; slope_pct: number | null; location?: ProfileLocation }
export interface Analysis { elevation_range_m: number | null; highest_point: ProfilePoint | null; lowest_point: ProfilePoint | null; elevation_coverage_pct: number; slope_coverage_pct: number; slope_summary: SlopeSummary; distance_m: number; ascent_m: number | null; descent_m: number | null; min_elevation_m: number | null; max_elevation_m: number | null; elevation_source: string; horizontal_crs: string; vertical_datum: string; parameters: { spacing_m: number; smoothing: string; climb_threshold_m: number }; profile: ProfilePoint[]; warnings: string[] }
export interface DemStatus { available: boolean; message: string; source?: string; license?: string; acquired_on?: string; vertical_datum?: string; crs?: string; resolution?: number[]; nodata?: number | null }
export interface LandcoverStatus { available: boolean; message: string; source?: string; license?: string; crs?: string; resolution?: number[]; year?: number }
export interface LandcoverResult { track_id: string; dataset_id: string; buffer_m: number; spacing_m: number; coverage_pct: number; class_stats: Array<{ class_code: number; label: string; color: string; length_m: number; pct: number }>; samples: Array<{ lon: number; lat: number; segment_index: number; class_code: number | null }>; warnings: string[] }
export interface ViewpointFeature { type: 'Feature'; id?: string; geometry: { type: 'Point'; coordinates: [number, number] }; properties: { name: string; category: string; note: string; photo_path?: string | null } }
export interface ViewpointCollection { type: 'FeatureCollection'; features: ViewpointFeature[] }
export interface LocalRoute { name: string; start_time: string | null; end_time: string | null; point_count: number; bounds: { west: number; south: number; east: number; north: number }; segments: Array<{ segment_index: number; coordinates: Array<[number, number]> }>; waypoints: Array<{ lon: number; lat: number; name: string }>; analysis: Analysis }
export interface RouteImagery { url: string; bounds: { west: number; south: number; east: number; north: number }; acquired_on: string; scene_id: string; cloud_cover_pct: number; source: string; resolution_m: number; crs: string }

const base = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'

async function request(url: string, options: RequestInit = {}) {
  try { return await fetch(url, { ...options, signal: globalThis.AbortSignal.timeout(20000) }) }
  catch (cause) { throw new Error(cause instanceof Error && cause.name === 'TimeoutError' ? '请求超时，请检查本机后端后重新导入。' : '无法连接本机 FastAPI 服务，请启动后端后重新导入。') }
}

async function readJson(response: Response) {
  const body = await response.json()
  if (!response.ok) {
    const message = body.message || body.detail?.message || (response.status === 404 ? '接口不存在，请重启后端服务并刷新页面' : `请求失败 (${response.status})`)
    throw new Error(message)
  }
  return body
}

export async function importGpx(file: File): Promise<ImportResult> {
  const data = new FormData()
  data.append('file', file)
  return readJson(await request(`${base}/api/tracks/import`, { method: 'POST', body: data }))
}

export async function getTrack(id: string): Promise<Track> {
  return readJson(await request(`${base}/api/tracks/${id}`))
}

export async function getAnalysis(id: string, source: 'gpx' | 'dem' = 'gpx'): Promise<Analysis> {
  return readJson(await request(`${base}/api/tracks/${id}/analysis?spacing_m=20&elevation_source=${source}`))
}

export async function getDemStatus(): Promise<DemStatus> {
  return readJson(await request(`${base}/api/dem/status`))
}

export async function getLandcoverStatus(): Promise<LandcoverStatus> {
  return readJson(await request(`${base}/api/landcover/status`))
}

export async function analyzeLandcover(trackId: string): Promise<LandcoverResult> {
  return readJson(await request(`${base}/api/landcover/analyze`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ track_id: trackId, dataset_id: 'esa-worldcover-2021-v200', buffer_m: 0 }) }))
}

export async function getViewpoints(): Promise<ViewpointCollection> {
  return readJson(await request(`${base}/api/viewpoints`))
}

export async function getRouteImagery(): Promise<RouteImagery> {
  const result = await readJson(await request(`${base}/api/route-imagery`))
  return { ...result, url: `${base}${result.url}` }
}

export async function createViewpoint(feature: ViewpointFeature): Promise<ViewpointFeature> {
  return readJson(await request(`${base}/api/viewpoints`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(feature) }))
}
