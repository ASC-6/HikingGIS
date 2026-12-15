import type { DisplayProduct } from './sentinel'

export interface SlopeSummary { uphill_pct: number; level_pct: number; downhill_pct: number; max_uphill_point: ProfilePoint | null; max_downhill_point: ProfilePoint | null; uphill_m: number; level_m: number; downhill_m: number; mean_abs_slope_pct: number | null; max_abs_slope_pct: number | null; slope_covered_m: number }
export interface ImportResult { track_id: string; segments: number; point_count: number; warnings: string[]; bounds: { west: number; south: number; east: number; north: number } }
export type TrackGeometry = { type: 'LineString'; coordinates: Array<[number, number, number?]> } | { type: 'Point'; coordinates: [number, number, number?] } | null
export interface Track { track_id: string; type: 'FeatureCollection'; features: Array<{ type: 'Feature'; properties: { segment_index: number; point_count: number }; geometry: TrackGeometry }>; metadata: { name: string; start_time: string | null; end_time: string | null; bounds: LocalRoute['bounds']; waypoints: LocalRoute['waypoints']; point_count: number; segment_count: number; warnings: string[] } }
export interface ProfileLocation { method: 'original_point' | 'geodesic_interpolation'; segment_index: number; left_point_index: number; right_point_index: number; fraction: number; segment_distance_m: number; segment_start_m: number; segment_end_m: number; left_distance_m: number; right_distance_m: number }
export interface ProfilePoint { gap?: boolean; distance_m: number; segment_index: number; lat: number; lon: number; elevation_m: number | null; slope_pct: number | null; location?: ProfileLocation }
export interface Analysis { timing?: import('./grades').Clock; elevation_range_m: number | null; highest_point: ProfilePoint | null; lowest_point: ProfilePoint | null; elevation_coverage_pct: number; slope_coverage_pct: number; slope_summary: SlopeSummary; distance_m: number; ascent_m: number | null; descent_m: number | null; min_elevation_m: number | null; max_elevation_m: number | null; elevation_source: string; horizontal_crs: string; vertical_datum: string; parameters: { spacing_m: number; smoothing: string; climb_threshold_m: number }; profile: ProfilePoint[]; warnings: string[] }
export type RouteComparisonSummary = Pick<Analysis,
  'distance_m' | 'ascent_m' | 'descent_m' | 'min_elevation_m' | 'max_elevation_m' |
  'elevation_coverage_pct' | 'highest_point' | 'lowest_point' | 'parameters' | 'warnings'
> & { profile?: ProfilePoint[]; timing?: import('./grades').Clock; name?: string; point_count: number; segment_count: number }
export interface DemStatus { available: boolean; message: string; source?: string; license?: string; acquired_on?: string; vertical_datum?: string; crs?: string; resolution?: number[]; nodata?: number | null }
export interface LandcoverStatus { available: boolean; message: string; source?: string; license?: string; crs?: string; resolution?: number[]; year?: number }
export interface LandcoverResult { track_id: string; dataset_id: string; buffer_m: number; spacing_m: number; coverage_pct: number; class_stats: Array<{ class_code: number; label: string; color: string; length_m: number; pct: number }>; samples: Array<{ lon: number; lat: number; segment_index: number; class_code: number | null }>; warnings: string[] }
export interface ViewpointFeature { type: 'Feature'; id?: string; geometry: { type: 'Point'; coordinates: [number, number] }; properties: { name: string; category: string; note: string; photo_path?: string | null } }
export interface ViewpointCollection { type: 'FeatureCollection'; features: ViewpointFeature[] }
export interface LocalRoute { name: string; start_time: string | null; end_time: string | null; point_count: number; bounds: { west: number; south: number; east: number; north: number }; segments: Array<{ segment_index: number; coordinates: Array<[number, number]> }>; waypoints: Array<{ lon: number; lat: number; name: string }>; analysis: Analysis }
export interface RouteImagery { url: string; bounds: { west: number; south: number; east: number; north: number }; acquired_on: string; scene_id: string; cloud_cover_pct: number; source: string; resolution_m: number; crs: string }
export interface LocalImageryStatus { available: boolean; message?: string; source?: string; scene_id?: string; acquired_on?: string; downloaded_on?: string; archived_on?: string; resolution_m?: number; crs?: string; original_crs?: string; bounds?: { west: number; south: number; east: number; north: number }; license?: string; attribution?: string; sha256?: string; image_url?: string }
export interface LandscapeInputSnapshot {
  kind: LandscapeOperation
  dataset_id: string
  dem_sha256: string
  algorithm: string
  parameters: Record<string, string | number>
  route_sha256?: string
  route_geometry_sha256?: string
  landcover_id?: string
  landcover_sha256?: string
}
export interface LandscapeGrid { input_snapshot?: LandscapeInputSnapshot | null; dataset_id: string; source: string; license: string; source_sha256: string; horizontal_crs: string; vertical_datum: string; width: number; height: number; transform: [number, number, number, number, number, number]; bounds_wgs84: { west: number; south: number; east: number; north: number }; persisted: boolean; algorithm: string }
export interface LandscapeTerrain extends LandscapeGrid { nodata_rule: string; units: Record<string, string>; fields: Record<'slope_deg' | 'aspect_deg' | 'hillshade' | 'relief_m', (number | null)[][]> }
export interface LandscapeViewshed extends LandscapeGrid { observers?: [number,number,number][]; cells: number[][]; parameters: { radius_m: number; observer_height_m: number }; observer_cell: [number, number]; area_m2: { visible_m2: number; hidden_m2: number; unknown_m2: number; valid_m2: number }; limitations: string }
export interface LandscapeLandcover { dataset_id?: string; sha256?: string; source: string; year: number; license: string; attribution: string; crs: string; nominal_resolution_m: number; classes: Array<{ code: number; name: string; color: string }>; note: string }
type CorridorRing = Array<[number, number]>
export interface LandscapeCorridor {
  segment_boundaries?: Array<{ segment_index: number; geometry: NonNullable<LandscapeCorridor['corridor_geometry']> }>
  input_snapshot?: LandscapeInputSnapshot | null; algorithm?: string; landcover?: LandscapeLandcover; dataset_id: string; source_sha256: string; track_id: string; corridor_geometry?: { type: 'Polygon'; coordinates: CorridorRing[] } | { type: 'MultiPolygon'; coordinates: CorridorRing[][] }; corridor_crs?: string; landcover_statistics: { available: boolean; message?: string; buffer_m: number; classes: Array<{ code: number; name: string; color: string; area_m2: number; pct_of_valid: number }>; coverage_pct: number; valid_area_m2: number; nodata_area_m2: number; unknown_area_m2: number; outside_area_m2: number; warning: string }; slope_landcover: { available: boolean; classes: Array<{ slope_class: string; cover_code: number; cover_name: string; area_m2: number }>; warning: string }; warning: string; persisted: boolean }
export type SceneLandscapeResult =
  | { kind: 'viewshed'; result: Omit<LandscapeViewshed, 'area_m2'> }
  | { kind: 'corridor'; result: LandscapeCorridor }
export interface LineOfSightPoint { longitude: number; latitude: number; height_offset_m: number }
export interface LineOfSightSample { lon: number; lat: number; distance_m: number; terrain_m: number | null; sight_m: number }
export interface LineOfSightResult {
  visible: boolean | null
  first_obstruction: LineOfSightSample | null
  samples: (LineOfSightSample & { status: 'clear' | 'obstruction' | 'unknown' })[]
  horizontal_distance_m: number
  height_difference_m: number
  spacing_m: number
  dem_resolution_m: number
  dataset_id: string
  source_sha256: string
  source: string
  license: string
  algorithm: string
  horizontal_crs: string
  vertical_datum: string
  limitations: string
}

const base = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8269'

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) { super(message) }
}

async function request(url: string, options: RequestInit = {}) {
  const timeout = globalThis.AbortSignal.timeout(20000)
  const signal = options.signal ? globalThis.AbortSignal.any([options.signal, timeout]) : timeout
  try { return await fetch(url, { ...options, signal }) }
  catch (cause) {
    options.signal?.throwIfAborted()
    throw new Error(cause instanceof Error && cause.name === 'TimeoutError' ? '请求超时，请检查本机后端。' : '无法连接本机 FastAPI 服务，请检查服务是否已启动。')
  }
}

async function readJson(response: Response) {
  const body = await response.json()
  if (!response.ok) {
    const message = body.message || (typeof body.detail === 'string' ? body.detail : body.detail?.message) || (response.status === 404 ? '接口不存在，请重启后端服务并刷新页面' : `请求失败 (${response.status})`)
    throw new ApiError(message, response.status, body.code ?? body.detail?.code)
  }
  return body
}

async function withCatalogRetry<T>(operation: () => Promise<T>, signal?: AbortSignal): Promise<T> {
  for (const delay of [500, 1000]) {
    signal?.throwIfAborted()
    try { return await operation() }
    catch (cause) {
      if (!(cause instanceof ApiError && cause.status === 503 && cause.code === 'CATALOG_BUSY')) throw cause
    }
    await new Promise<void>((resolve, reject) => {
      const abort = () => { globalThis.clearTimeout(timer); reject(signal?.reason) }
      const timer = globalThis.setTimeout(() => { signal?.removeEventListener('abort', abort); resolve() }, delay)
      if (signal?.aborted) abort()
      else signal?.addEventListener('abort', abort, { once: true })
    })
  }
  signal?.throwIfAborted()
  return operation()
}
export async function getLocalImagery(): Promise<LocalImageryStatus> { return readJson(await request(`${base}/api/imagery/local/status`)) }
export function localImageryUrl(path: string): string { return new URL(path, base).href }
export async function sentinelRequest<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  return readJson(await request(`${base}/api/sentinel${path}`, body === undefined ? { signal } : {
    signal, method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }))
}
export async function importLocalGeoTiff(file: File, metadata: File): Promise<{ id: string; duplicate: boolean }> {
  if (file.size > 32 * 1024 ** 2) throw new Error('GeoTIFF 文件上限为 32 MiB。')
  if (metadata.size > 2048) throw new Error('来源 JSON 文件上限为 2 KiB。')
  const bytes = new Uint8Array(await metadata.arrayBuffer())
  const header = globalThis.btoa(String.fromCharCode(...bytes))
  return readJson(await request(`${base}/api/sentinel/library/local-geotiff`, {
    method: 'POST', body: file, headers: { 'Content-Type': 'image/tiff', 'X-HikingGIS-Imagery-Metadata': header },
  }))
}
export async function getLandscapeTerrain(datasetId: string, signal?: AbortSignal): Promise<LandscapeTerrain> { return readJson(await request(`${base}/api/landscape/terrain/${encodeURIComponent(datasetId)}`, { signal })) }
export async function analyzeLandscapeViewshed(data: { dataset_id: string; longitude: number; latitude: number; observer_height_m: number; target_height_m: number; radius_m: number }, comparison = false): Promise<LandscapeViewshed> { return readJson(await request(`${base}/api/landscape/viewshed${comparison ? "?comparison=true":""}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })) }
export async function analyzeLandscapeCorridor(datasetId: string, trackId: string, bufferM: number, signal?: AbortSignal): Promise<LandscapeCorridor> { return readJson(await request(`${base}/api/landscape/corridor`, { signal, method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ dataset_id: datasetId, track_id: trackId, buffer_m: bufferM }) })) }
export async function getLandscapeLandcover(): Promise<LandscapeLandcover> { return readJson(await request(`${base}/api/landscape/landcover`)) }
export interface LandscapeArtifact { artifact_id: string; dataset_id: string; kind: string; status: string; sha256: string; created_at: string }
export async function saveLandscapeArtifact(data: Record<string, unknown>): Promise<{ artifact_id: string }> {
  return readJson(await request(`${base}/api/landscape/artifacts`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...data, confirmed: true }),
  }))
}
export async function getLandscapeArtifacts(): Promise<{ artifacts: LandscapeArtifact[] }> {
  return readJson(await request(`${base}/api/landscape/artifacts`))
}
export function landscapeArtifactUrl(id: string) { return `${base}/api/landscape/artifacts/${encodeURIComponent(id)}` }
export async function getSceneLandscapeArtifact(id: string, signal?: AbortSignal): Promise<SceneLandscapeResult> {
  return readJson(await request(landscapeArtifactUrl(id), { signal, headers: { Accept: 'application/vnd.hikinggis.scene+json' } }))
}
export async function analyzeLineOfSight(data: { dataset_id: string; from: LineOfSightPoint; to: LineOfSightPoint; spacing_m: number | null }, signal?: AbortSignal): Promise<LineOfSightResult> {
  return readJson(await request(`${base}/api/landscape/line-of-sight`, {
    signal, method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  }))
}
export async function getLandscapeCoverPreview(trackId: string): Promise<{ dataset: LandscapeLandcover; preview: { bounds: number[]; width: number; height: number; horizontal_crs: string; resampling: string; mask: string }; png_base64: string; warning: string }> { return readJson(await request(`${base}/api/landscape/landcover-preview/${encodeURIComponent(trackId)}`)) }

export async function importGpx(file: File): Promise<ImportResult> {
  const data = new FormData()
  data.append('file', file)
  return readJson(await request(`${base}/api/tracks/import`, { method: 'POST', body: data }))
}

export async function analyzeComparisonGpx(file: File, signal: globalThis.AbortSignal): Promise<RouteComparisonSummary> {
  const url = new globalThis.URL(base, window.location.href)
  if (!['localhost', '127.0.0.1', '[::1]'].includes(url.hostname) ||
      !['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
    throw new Error('双路线对比只允许使用本机后端，请检查 API 地址。')
  }
  const data = new FormData()
  data.append('file', file)
  return readJson(await request(new globalThis.URL('/api/tracks/compare', url).href, {
    method: 'POST', body: data, signal, redirect: 'error', credentials: 'omit', cache: 'no-store',
  }))
}

export async function getTrack(id: string): Promise<Track> {
  return readJson(await request(`${base}/api/tracks/${encodeURIComponent(id)}`))
}

export async function getRouteSession(id: string): Promise<{ active: boolean }> {
  return readJson(await request(`${base}/api/route-session?track_id=${encodeURIComponent(id)}`, { cache: 'no-store' }))
}

export async function getAnalysis(id: string, source: 'gpx' | 'dem' = 'gpx'): Promise<Analysis> {
  return readJson(await request(`${base}/api/tracks/${encodeURIComponent(id)}/analysis?spacing_m=20&elevation_source=${source}`))
}

export async function getDemStatus(): Promise<DemStatus> {
  return readJson(await request(`${base}/api/dem/status`))
}

export async function getTinData(): Promise<[unknown, unknown]> {
  return Promise.all([
    request(`${base}/api/terrain/tin`).then(readJson),
    request(`${base}/api/terrain/tin/metadata`).then(readJson),
  ])
}

export interface DemSurface { dataset_id: string; product_id: string; source: string; license: string; resolution_m: number; sha256: string; grid: unknown; manifest?: { source_sha256: string; chunks: Array<{ key: string; status: string }> } }
export interface DrapedTrack { track_id: string; dataset_id: string; segments: Array<{ segment_index: number; coordinates: Array<[number, number, number]>; segment_distances_m?: number[] }>; missing_count: number; sampling_method: string; spacing_m?: number; start: [number, number, number] | null; end: [number, number, number] | null; cache_hit: boolean | null; cache_message: string | null }
export interface TerrainElevation { valid: boolean; elevation_m: number | null; longitude: number; latitude: number; dataset_id: string; source: string; license: string; horizontal_crs: string; vertical_datum: string; resolution_m: number; sampling_method: string; sha256: string; reason: string | null }
export async function getDemSurface(datasetId: string): Promise<DemSurface> {
  return readJson(await request(`${base}/api/terrain/surface/${encodeURIComponent(datasetId)}`))
}
export async function getTerrainChunk(productId: string, key: string): Promise<{ chunk: { format: string; recipe: { source_sha256: string; horizontal_crs: string; vertical_datum: string }; vertices: [number, number, number][]; triangles: [number, number, number][] } }> {
  return readJson(await request(`${base}/api/terrain/chunks/${encodeURIComponent(productId)}/${encodeURIComponent(key)}`))
}
export async function retryChunkedGrid(jobId: string): Promise<{ job_id: string }> {
  return readJson(await request(`${base}/api/terrain/grid-jobs/${encodeURIComponent(jobId)}/retry`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirmed: true }),
  }))
}
export async function createTerrainGrid(datasetId: string): Promise<{ reused: boolean; product_id: string; job_id: string | null }> {
  return readJson(await request(`${base}/api/terrain/grid-jobs`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ dataset_id: datasetId, confirmed: true }) }))
}
export async function getDrapedTrack(trackId: string, datasetId: string, bufferM = 3000, registerCache = true): Promise<DrapedTrack> {
  return readJson(await request(`${base}/api/terrain/drape`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ track_id: trackId, dataset_id: datasetId, buffer_m: bufferM, register_cache: registerCache }) }))
}
export async function queryTerrainElevation(datasetId: string, lon: number, lat: number, method: 'triangle' | 'bilinear' | 'nearest' = 'triangle'): Promise<TerrainElevation> {
  return readJson(await request(`${base}/api/terrain/elevation/${encodeURIComponent(datasetId)}?longitude=${encodeURIComponent(lon)}&latitude=${encodeURIComponent(lat)}&method=${method}`))
}

export interface CatalogStatus { available: boolean; message?: string; schema_version?: number; dem_count?: number }
export type LandscapeOperation = 'terrain' | 'viewshed' | 'corridor'
export interface CapabilityStatus { status: 'available' | 'unavailable' | 'unverified'; reason: string }
export interface LandscapeCapability { calculation: CapabilityStatus; preview: CapabilityStatus }
export interface CatalogDataset { landscape_capabilities?: Record<LandscapeOperation, LandscapeCapability>; dataset_id: string; display_name: string | null; source_name: string; license: string; horizontal_crs: string; vertical_datum: string; resolution_m: number | null; sha256: string; relative_path: string; nodata: number | null; valid_ratio: number | null; unit: string | null; acquired_on: string | null; attribution: string | null; restrictions: string | null; source_version: string | null }
export async function getCatalogStatus(signal?: AbortSignal): Promise<CatalogStatus> {
  return withCatalogRetry(async () => readJson(await request(`${base}/api/catalog/status`, { signal })), signal)
}
export async function createCatalog(): Promise<{ created: boolean; message: string }> {
  return readJson(await request(`${base}/api/catalog/create`, { method: 'POST' }))
}
export async function getCatalogDatasets(includeLandscape = false): Promise<{ datasets: CatalogDataset[] }> {
  const query = includeLandscape ? '?landscape_capabilities=true' : ''
  return readJson(await request(`${base}/api/catalog/datasets${query}`))
}
export interface CatalogProduct { product_id: string; dataset_id: string; status: string; format: string; vertical_datum: string; sha256: string; resolution_m: number | null; horizontal_crs: string; product_version: string }
export interface CatalogJob { job_id: string; status: string; progress: number | null; error_message: string | null; output_product_id: string | null; parameters_json: string }
export interface CatalogTin { tin_id: string; vertex_count: number; triangle_count: number; vertical_datum: string; sha256: string }
export async function getCatalogProducts(): Promise<{ products: CatalogProduct[] }> { return readJson(await request(`${base}/api/catalog/products`)) }
export async function getCatalogImagery(): Promise<{ products: DisplayProduct[] }> { return readJson(await request(`${base}/api/catalog/imagery`)) }
export async function getCatalogJobs(): Promise<{ jobs: CatalogJob[] }> { return readJson(await request(`${base}/api/catalog/jobs`)) }
export async function getCatalogRecovery(): Promise<{ jobs: Array<{ job_id: string; assessment: string; message: string; retry_verification: boolean }> }> { return readJson(await request(`${base}/api/catalog/jobs/recovery`)) }
export interface CacheIndex { index_id: string; sha256: string | null; status: 'referenced' | 'unreferenced' | 'needs_review' }
export async function getCacheIndexes(): Promise<{ counts: Record<string, number>; indexes: CacheIndex[] }> { return readJson(await request(`${base}/api/terrain/cache-indexes`)) }
export async function cleanupCacheIndexes(selections: Array<{ index_id: string; sha256: string }>): Promise<{ removed: number; failed_index_ids: string[] }> { return readJson(await request(`${base}/api/terrain/cache-indexes/cleanup`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ selections, confirmed: true }) })) }
export async function getCatalogTins(): Promise<{ tins: CatalogTin[] }> { return readJson(await request(`${base}/api/catalog/tins`)) }
export interface Reconciliation { missing: string[]; hash_mismatch: string[]; unregistered: string[]; manifest_missing: string[]; manifest_invalid: string[]; manifest_orphan: string[] }
export async function getCatalogReconciliation(): Promise<{ reconciliation: Reconciliation }> { return readJson(await request(`${base}/api/catalog/reconciliation`)) }
export async function getCatalogProduct(id: string): Promise<{ product: CatalogProduct; dependencies: { routes: number; children: number; jobs: number } }> { return readJson(await request(`${base}/api/catalog/products/${encodeURIComponent(id)}`)) }
export async function verifyCatalogProduct(id: string): Promise<{ valid: boolean; product_id: string; message?: string; verification?: { vertex_count: number; triangle_count: number; size_bytes: number; sha256: string } }> { return readJson(await request(`${base}/api/catalog/products/${encodeURIComponent(id)}/verify`)) }
export async function getCatalogJobEvents(id: string): Promise<{ events: Array<{ action: string; occurred_at: string }> }> { return readJson(await request(`${base}/api/catalog/jobs/${encodeURIComponent(id)}/events`)) }
export async function runProductVerificationJob(productId: string): Promise<{ job: CatalogJob }> {
  const jobId = `verify-${globalThis.crypto.randomUUID()}`
  return readJson(await request(`${base}/api/catalog/jobs/verify-product`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ job_id: jobId, product_id: productId }) }))
}
export async function retryProductVerificationJob(originalJobId: string): Promise<{ job: CatalogJob }> {
  const jobId = `verify-${globalThis.crypto.randomUUID()}`
  return readJson(await request(`${base}/api/catalog/jobs/${encodeURIComponent(originalJobId)}/retry-verification`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ job_id: jobId, confirmed: true }) }))
}
export interface SavedRoute { route_id: string; name: string; privacy: string; length_m: number | null; point_count: number | null; segment_count: number | null; imported_at: string | null }
export async function getSavedRoutes(): Promise<{ routes: SavedRoute[] }> { return readJson(await request(`${base}/api/catalog/routes`)) }
export async function saveCurrentRoute(trackId: string): Promise<{ route_id: string; created: boolean; omitted_segments: number; message: string }> {
  return readJson(await request(`${base}/api/tracks/${encodeURIComponent(trackId)}/save`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirmed: true }) }))
}
export async function loadSavedRoute(routeId: string): Promise<{ track_id: string; message: string }> {
  return readJson(await request(`${base}/api/catalog/routes/${encodeURIComponent(routeId)}/load`, { method: 'POST' }))
}
export async function linkCurrentRouteProduct(trackId: string, productId: string): Promise<{ created: boolean; message: string }> {
  return readJson(await request(`${base}/api/tracks/${encodeURIComponent(trackId)}/link-product`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirmed: true, product_id: productId }) }))
}

export interface DemCandidate {
  dataset_id: string
  vertical_datum?: string
  source?: string
  selection_status?: string
  coverage_status?: 'full' | 'partial' | 'none' | 'undetermined'
  status?: string
  message?: string
  coverage?: { route_coverage_ratio: number | null; aoi_coverage_ratio: number; route_method: string; aoi_method: string }
}
export async function getTerrainCandidates(trackId: string, bufferM = 3000, signal?: AbortSignal): Promise<{ candidates: DemCandidate[]; message: string }> {
  return withCatalogRetry(async () => readJson(await request(`${base}/api/terrain/dem-candidates`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ track_id: trackId, buffer_m: bufferM }), signal,
  })), signal)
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

export async function getRouteImagery(): Promise<RouteImagery | null> {
  try {
    const result = await readJson(await request(`${base}/api/route-imagery`))
    return { ...result, url: `${base}${result.url}` }
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 404 && cause.code === 'IMAGERY_UNAVAILABLE') return null
    throw cause
  }
}

export async function createViewpoint(feature: ViewpointFeature): Promise<ViewpointFeature> {
  return readJson(await request(`${base}/api/viewpoints`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(feature) }))
}

export async function planViews(data:{dataset_id:string;source_sha256:string;points:import('./viewGroup').Point[];radius_m:number}): Promise<import('./viewGroup').Plan> {
  return readJson(await request(`${base}/api/landscape/viewshed-plan`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}))
}

export interface AlignedLayer {
  key: string; grid_sha256: string; dataset_id: string; image_url: string; dem_sha256: string
  crs: string; transform: number[]; width: number; height: number; coverage_pct: number
  valid_dem_pixels: number; intersection_pixels: number; display_crs: string; display_transform: number[]
  display_bounds: NonNullable<LocalImageryStatus['bounds']>
}
export interface CommonGrid {
  grid_sha256: string; shared_pixels: number; coverage_pct: number; bounds: AlignedLayer['display_bounds'] | null
}
export async function alignImagery(dataset: string, product: string): Promise<AlignedLayer> {
  return readJson(await request(base + '/api/imagery/aligned/' + encodeURIComponent(dataset) + '/' +
    encodeURIComponent(product || 'legacy'), { method: 'POST' }))
}
export async function alignCover(dataset: string): Promise<AlignedLayer & { dataset: LandscapeLandcover }> {
  return readJson(await request(base + '/api/imagery/classified/' + encodeURIComponent(dataset), { method: 'POST' }))
}
export async function commonGrid(rgb: string, cover: string): Promise<CommonGrid> {
  return readJson(await request(base + '/api/imagery/common/' + encodeURIComponent(rgb) + '/' + encodeURIComponent(cover)))
}

export async function inspectGeoTiff(file: File): Promise<{
  fields: Record<string, string | string[]>; width: number; height: number; crs: string
}> {
  if (file.size > 32 * 1024 ** 2) throw new Error('GeoTIFF 文件上限为 32 MiB。')
  return readJson(await request(base + '/api/sentinel/library/inspect', {
    method: 'POST', body: file, headers: { 'Content-Type': 'image/tiff' },
  }))
}

export async function validLandscapeInput(snapshot: LandscapeInputSnapshot, signal?: AbortSignal): Promise<boolean> {
  const result = await readJson(await request(base + '/api/landscape/validate-input', {
    signal, method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(snapshot),
  }))
  return result?.matches === true
}
