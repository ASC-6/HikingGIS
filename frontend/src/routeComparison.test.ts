import { afterEach, describe, expect, it, vi } from 'vitest'
import type { RouteComparisonSummary } from './api'
import { comparisonDifference, createRouteComparison } from './routeComparison'

function gpx(name: string) {
  return new File(['<gpx/>'], name)
}

function summary(distance_m: number): RouteComparisonSummary {
  return {
    distance_m, ascent_m: 0, descent_m: 0, max_elevation_m: 120, min_elevation_m: 100,
    elevation_coverage_pct: 100, highest_point: null, lowest_point: null,
    parameters: { spacing_m: 20, smoothing: 'median', climb_threshold_m: 3 },
    warnings: [], point_count: 5, segment_count: 2,
  }
}

function deferred<T>() {
  let resolve!: (answer: T) => void
  let reject!: (reason: Error) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

describe('双路线比较状态', () => {
  it('允许两个槽位使用同一来源并各自清空', async () => {
    const analyze = vi.fn().mockResolvedValue(summary(100))
    const state = createRouteComparison(analyze)
    const file = gpx('same.gpx')
    await Promise.all([state.select('A', file), state.select('B', file)])
    expect(analyze).toHaveBeenCalledTimes(2)
    expect(state.slots.A).toEqual(state.slots.B)
    state.clear('B')
    state.clear('B')
    expect(state.slots.A.status).toBe('ready')
    expect(state.slots.B).toEqual({ status: 'empty' })
  })

  it('拒绝无效槽位和不存在的路线 ID，文件后缀错误不会发送请求', async () => {
    const analyze = vi.fn()
    const state = createRouteComparison(analyze)
    await state.select('C', gpx('unknown.gpx'))
    await state.select('missing-route-id', gpx('unknown.gpx'))
    state.clear('__proto__')
    expect(state.slots).toEqual({ A: { status: 'empty' }, B: { status: 'empty' } })
    await state.select('B', gpx('bad.xml'))
    expect(state.slots.B.status).toBe('error')
    expect(analyze).not.toHaveBeenCalled()
  })

  it('取消同槽较旧请求，两侧并发完成时各自更新', async () => {
    const aOld = deferred<RouteComparisonSummary>()
    const aNew = deferred<RouteComparisonSummary>()
    const b = deferred<RouteComparisonSummary>()
    const analyze = vi.fn().mockReturnValueOnce(aOld.promise).mockReturnValueOnce(b.promise).mockReturnValueOnce(aNew.promise)
    const state = createRouteComparison(analyze)
    const first = state.select('A', gpx('old.gpx'))
    const second = state.select('B', gpx('b.gpx'))
    const third = state.select('A', gpx('new.gpx'))
    expect(analyze.mock.calls[0][1].aborted).toBe(true)
    expect(analyze.mock.calls[1][1].aborted).toBe(false)
    aNew.resolve(summary(200))
    b.resolve(summary(500))
    aOld.resolve(summary(100))
    await Promise.all([first, second, third])
    expect(state.slots.A).toEqual({ status: 'ready', fileName: 'new.gpx', summary: summary(200) })
    expect(state.slots.B).toEqual({ status: 'ready', fileName: 'b.gpx', summary: summary(500) })
  })

  it('连续更换、失败和清空不会让较旧结果复活或影响另一侧', async () => {
    const a = deferred<RouteComparisonSummary>()
    const bOld = deferred<RouteComparisonSummary>()
    const bMid = deferred<RouteComparisonSummary>()
    const analyze = vi.fn().mockReturnValueOnce(a.promise).mockReturnValueOnce(bOld.promise)
      .mockReturnValueOnce(bMid.promise).mockResolvedValueOnce(summary(600))
    const state = createRouteComparison(analyze)
    const failed = state.select('A', gpx('broken.gpx'))
    const first = state.select('B', gpx('old.gpx'))
    const second = state.select('B', gpx('mid.gpx'))
    await state.select('B', gpx('new.gpx'))
    a.reject(new Error('GPX XML 格式无效'))
    bOld.reject(new Error('late failure'))
    await Promise.all([failed, first])
    expect(state.slots.A).toMatchObject({ status: 'error', message: 'GPX XML 格式无效' })
    expect(state.slots.B.status).toBe('ready')
    state.clear('B')
    bMid.resolve(summary(100))
    await second
    expect(state.slots.B).toEqual({ status: 'empty' })
  })

  it('差值方向为 B−A，只比较有限的数值', () => {
    expect(comparisonDifference(20, 30)).toBe(10)
    expect(comparisonDifference(75, 50)).toBe(-25)
    expect(comparisonDifference(0, 0)).toBe(0)
    expect(comparisonDifference(0, null)).toBeNull()
    expect(comparisonDifference(null, 0)).toBeNull()
    expect(comparisonDifference(Infinity, 0)).toBeNull()
    expect(comparisonDifference(10, NaN)).toBeNull()
    expect(comparisonDifference(-1e308, 1e308)).toBeNull()
  })
})

describe('双路线对比 API 地址', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
    vi.unstubAllGlobals()
    vi.resetModules()
  })

  it('在调用 fetch 前拒绝远程地址', async () => {
    vi.resetModules()
    vi.stubEnv('VITE_API_BASE_URL', 'https://example.invalid')
    vi.stubGlobal('window', { location: { href: 'http://127.0.0.1:5173/' } })
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    const { analyzeComparisonGpx } = await import('./api')
    await expect(analyzeComparisonGpx(gpx('test.gpx'), new globalThis.AbortController().signal))
      .rejects.toThrow('只允许使用本机后端')
    expect(fetch).not.toHaveBeenCalled()
  })

  it('通过单次本机 POST 提交文件，拒绝重定向', async () => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://[::1]:8000')
    vi.stubGlobal('window', { location: { href: 'http://127.0.0.1:5173/' } })
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(summary(100))))
    vi.stubGlobal('fetch', fetch)
    const { analyzeComparisonGpx } = await import('./api')
    expect(await analyzeComparisonGpx(gpx('test.gpx'), new globalThis.AbortController().signal)).toEqual(summary(100))
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith('http://[::1]:8000/api/tracks/compare',
      expect.objectContaining({ method: 'POST', redirect: 'error', credentials: 'omit', body: expect.any(FormData) }))
  })
})
