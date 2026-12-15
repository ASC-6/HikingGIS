import { describe, it, expect } from 'vitest'
import { cogFailure, cogMode, matchesCogPlan, type CogPlan, type CogStatus } from './earthSearchCogApproval'

const status: CogStatus = { mode: 'authorized_https', public_download: true, qualified_items: ['scene'],
  max_band_reads: 3, resume: false, automatic_retry: false }
const plan: CogPlan = { mode: 'authorized_https', public_download: true, item_id: 'scene', provider_id: 'earth-search',
  plan_id: 'e'.repeat(32), plan_sha256: 'a'.repeat(64), grant_sha256: 'b'.repeat(64), approval_ttl_s: 900,
  transfer_ttl_s: 300, purpose: 'isolated_authorized_earth_search_cog', budget_bytes: 30,
  assets: ['B04', 'B03', 'B02'].map((band, index) => ({
    item_id: 'scene', band, size_bytes: 10, etag: '"v1"', sha256: String(index).repeat(64),
  })),
}

describe('COG one-shot approval guard', () => {
  it('fails closed for disabled, ambiguous or retryable statuses', () => {
    expect(cogMode(status)).toBe('authorized_https')
    expect(cogMode({ ...status, mode: 'disabled', public_download: false })).toBeUndefined()
    expect(cogMode({ ...status, public_download: false })).toBeUndefined()
    expect(cogMode({ ...status, mode: 'mock' })).toBeUndefined()
    expect(cogMode({ ...status, automatic_retry: true })).toBeUndefined()
    expect(cogMode({ ...status, resume: true })).toBeUndefined()
  })
  it('checks mode and allow flag in both plan and status', () => {
    expect(matchesCogPlan(plan, status, 'scene')).toBe(true)
    expect(matchesCogPlan({ ...plan, public_download: false }, status, 'scene')).toBe(false)
    expect(matchesCogPlan({ ...plan, grant_sha256: undefined }, status, 'scene')).toBe(false)
    const mock = { ...status, mode: 'mock', public_download: false } as const
    expect(matchesCogPlan(plan, mock, 'scene')).toBe(false)
    expect(matchesCogPlan({ ...plan, mode: 'mock', public_download: false, grant_sha256: undefined,
      purpose: 'isolated_mock_rgb_product' }, mock, 'scene')).toBe(true)
  })
  it('pins one item, exact three ordered bands, exact budget, and duration', () => {
    expect(matchesCogPlan(plan, status, 'other')).toBe(false)
    expect(matchesCogPlan({ ...plan, assets: [...plan.assets].reverse() }, status, 'scene')).toBe(false)
    expect(matchesCogPlan({ ...plan, assets: plan.assets.slice(1) }, status, 'scene')).toBe(false)
    expect(matchesCogPlan({ ...plan, budget_bytes: 31 }, status, 'scene')).toBe(false)
    expect(matchesCogPlan({ ...plan, approval_ttl_s: 0 }, status, 'scene')).toBe(false)
  })
  it('distinguishes exhausted and expired grants', () => {
    expect(cogFailure('failed: GRANT_ALREADY_CONSUMED')).toContain('授权已使用')
    expect(cogFailure('failed: GRANT_TIME')).toContain('授权已过期')
  })
})


it('shows a definitive timeout only when the backend confirms it', () => {
  expect(cogFailure('TIME_LIMIT', 'unknown')).toBe('读取超时已停止，未入库，未自动重试。')
  expect(cogFailure('unconfirmed', 'unknown')).toBe('unknown')
})
