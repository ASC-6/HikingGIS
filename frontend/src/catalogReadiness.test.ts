import { afterEach, describe, expect, it, vi } from 'vitest'
import { getCatalogStatus, getTerrainCandidates } from './api'

const busy = () => Response.json({ code: 'CATALOG_BUSY', message: '暂被占用' }, { status: 503 })

describe('local catalog readiness', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it('retries a short lock and returns the ready catalog', async () => {
    vi.useFakeTimers()
    const fetch = vi.fn().mockResolvedValueOnce(busy()).mockResolvedValueOnce(Response.json({ available: true }))
    vi.stubGlobal('fetch', fetch)
    const result = getCatalogStatus()
    await vi.advanceTimersByTimeAsync(500)
    expect(await result).toMatchObject({ available: true })
    expect(fetch).toHaveBeenCalledTimes(2)
  })

  it('reports incompatible schema immediately', async () => {
    const fetch = vi.fn().mockResolvedValue(Response.json({ code: 'CATALOG_SCHEMA_UNSUPPORTED', message: '版本不兼容' }, { status: 409 }))
    vi.stubGlobal('fetch', fetch)
    await expect(getCatalogStatus()).rejects.toMatchObject({ status: 409, code: 'CATALOG_SCHEMA_UNSUPPORTED' })
    expect(fetch).toHaveBeenCalledOnce()
  })

  it('cancels the retry when the active route changes', async () => {
    vi.useFakeTimers()
    const fetch = vi.fn().mockResolvedValueOnce(busy())
    vi.stubGlobal('fetch', fetch)
    const controller = new globalThis.AbortController()
    const result = expect(getTerrainCandidates('route', 3000, controller.signal)).rejects.toMatchObject({ name: 'AbortError' })
    await vi.advanceTimersByTimeAsync(0)
    controller.abort()
    await result
    await vi.runAllTimersAsync()
    expect(fetch).toHaveBeenCalledOnce()
  })
})
