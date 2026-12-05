import type { MapBounds } from './routeMap'

type Ring = [number, number][]
export type Footprint = { type: 'Polygon'; coordinates: Ring[] } | { type: 'MultiPolygon'; coordinates: Ring[][] }
export interface AOI { aoi_id: string; geometry: Footprint; bounds: number[]; external_bounds: number[][]; area_m2: number; buffer_m: number; method: string }
export interface Product {
  id: string; name: string; platform: string; tile: string; acquired: string; processed: string | null
  coverage_pct: number; catalogue_coverage_pct?: number; footprint: Footprint; cloud_pct: number | null; online: boolean | null
  size_bytes: number | null; quicklook_id: string | null; download_source: string
  baseline?: string
}
export interface Search { search_id: string; products: Product[]; truncated: boolean; skipped: number; preview_allowed?: boolean }
export interface SearchPlan {
  plan_id: string; start_utc: string; end_utc_exclusive: string; page_size: number; max_pages: number; include_preview: boolean
}
export type AuthState = 'unconfigured' | 'unauthenticated' | 'authenticated' | 'refreshing' | 'reauth_required' | 'unavailable' | 'config_error'
export interface SentinelStatus {
  source: string; download_configured: boolean; storage_free_bytes: number; storage_reserve_bytes: number
  auth: { state: AuthState; source: 'windows_dpapi' | 'process_access_token' | null; last_success_at: string | null; message: string | null }
}
export interface DownloadPlan {
  products: { id: string; zip_path: string; present: boolean; occupied: boolean; over_limit: boolean }[]
  storage_root: string; storage_free_bytes: number; storage_reserve_bytes: number; required_bytes: number
  process_required_bytes: number; outputs: string[]
  plan_id?: string; peak_required_bytes: number; available_after_peak_bytes: number; download_source: string
}
export interface ImageryJob {
  id: string; kind: 'download' | 'process'; status: string; message: string; products: Product[]
  bytes_done: number; bytes_total: number | null; cancel_requested: boolean; track_id: string; output_id: string | null
}
export interface RawProduct { product: Product; path: string; file_present: boolean; sha256: string; downloaded: string }
export interface DisplayProduct {
  id: string; track_id: string; image_url: string; acquired: string; crs: string; bounds: MapBounds
  attribution: string; license_url: string; local_directory: string; files_present: boolean
  files: Record<string, { sha256: string; size_bytes: number }>; valid_pct: number; local_cloud_pct: number | null
  bands: string[]; nominal_resolution_m: number; sources: RawProduct[]; aoi: AOI
  parameters: { mask_scl: boolean; overlap: string }
}
export interface Library { originals: RawProduct[]; products: DisplayProduct[] }
export interface Overlay { id: string; geometry: Footprint; color: string; highlighted?: boolean }
export const jobLabels: Record<string, string> = {
  queued: '排队中', downloading: '下载中', verifying: '校验中', verified: '已验证',
  processing: '处理中', succeeded: '产品可用', failed: '失败', cancelled: '已取消', interrupted: '已中断',
}
export const activeJobs = new Set(['queued', 'downloading', 'verifying', 'processing'])
export const sceneSelections = new Map<string, { id: string; visible: boolean; opacity: number }>()
export const publicAOIId = 'public-munich'
export const wugongshanAOIId = 'public-wugongshan'
export function imageryMatchesRoute(item: DisplayProduct, trackId: string | null, route?: MapBounds) {
  if (item.track_id === trackId || item.track_id === publicAOIId) return true
  if (item.track_id !== wugongshanAOIId || !route) return false
  const { west, south, east, north } = item.bounds
  return route.west < east && west < route.east && route.south < north && south < route.north
}
export const authLabels: Record<AuthState, string> = {
  unconfigured: '未配置', unauthenticated: '未认证', authenticated: '已认证', refreshing: '正在刷新',
  reauth_required: '需要重新授权', unavailable: 'CDSE 服务暂不可用', config_error: '配置错误',
}
export function formatBytes(value: number | null) {
  if (value == null) return '未知'
  if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(2)} GiB`
  if (value >= 1024 ** 2) return `${(value / 1024 ** 2).toFixed(1)} MiB`
  return `${(value / 1024).toFixed(1)} KiB`
}
