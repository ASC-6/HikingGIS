export type CogMode = 'mock' | 'authorized_https'
export type CogStatus = {
  mode: CogMode | 'disabled'
  public_download: boolean
  qualified_items: string[]
  max_band_reads: number
  resume: boolean
  automatic_retry: boolean
}
export type CogPlan = {
  plan_id: string; plan_sha256: string; item_id: string; budget_bytes: number; purpose: string
  provider_id: string; mode: CogMode; public_download: boolean; grant_sha256?: string
  approval_ttl_s: number; transfer_ttl_s: number
  assets: { item_id: string; band: string; size_bytes: number; etag: string; sha256: string }[]
}
const SHA = /^[a-f0-9]{64}$/
const ID = /^[a-f0-9]{32}$/
const ETAG = /^"[a-zA-Z0-9_.-]{1,159}"$/
const BANDS = ['B04', 'B03', 'B02']

export function cogMode(status?: CogStatus): CogMode | undefined {
  if (!status || !Array.isArray(status.qualified_items) || status.max_band_reads !== 3 ||
      status.resume !== false || status.automatic_retry !== false) return
  if (status.mode === 'mock' && status.public_download === false) return 'mock'
  if (status.mode === 'authorized_https' && status.public_download === true) return 'authorized_https'
}

export function matchesCogPlan(plan: CogPlan, status: CogStatus | undefined, selected: string): boolean {
  const mode = cogMode(status)
  if (!plan || !mode || !status?.qualified_items.includes(selected) || plan.item_id !== selected ||
      plan.mode !== mode || plan.public_download !== (mode === 'authorized_https') ||
      plan.provider_id !== 'earth-search' || !ID.test(plan.plan_id) || !SHA.test(plan.plan_sha256)) return false
  if (mode === 'authorized_https'
    ? plan.purpose !== 'isolated_authorized_earth_search_cog' || !plan.grant_sha256 || !SHA.test(plan.grant_sha256)
    : plan.purpose !== 'isolated_mock_rgb_product' || plan.grant_sha256 !== undefined) return false
  return Number.isSafeInteger(plan.approval_ttl_s) && plan.approval_ttl_s > 0 && plan.approval_ttl_s <= 900 &&
    Number.isSafeInteger(plan.transfer_ttl_s) && plan.transfer_ttl_s > 0 && plan.transfer_ttl_s <= 300 &&
    Number.isSafeInteger(plan.budget_bytes) && plan.budget_bytes > 0 && plan.budget_bytes <= 600 * 1024 ** 2 &&
    Array.isArray(plan.assets) && plan.assets.length === BANDS.length &&
    plan.assets.every((asset, i) => asset && asset.band === BANDS[i] && asset.item_id === selected &&
      Number.isSafeInteger(asset.size_bytes) && asset.size_bytes > 0 && SHA.test(asset.sha256) && ETAG.test(asset.etag)) &&
    new Set(plan.assets.map(asset => asset.sha256)).size === BANDS.length &&
    plan.assets.reduce((sum, asset) => sum + asset.size_bytes, 0) === plan.budget_bytes
}

export function cogFailure(message: string, fallback = message): string {
  if (message.includes('GRANT_ALREADY_CONSUMED')) return '公网授权已使用，本次不会再次读取。'
  if (message.includes('GRANT_TIME')) return '公网授权已过期或未生效，本次未获准读取。'
  if (message === 'TIME_LIMIT') return '读取超时已停止，未入库，未自动重试。'
  return fallback
}
