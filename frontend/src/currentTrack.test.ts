import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createCurrentTrack } from './currentTrack'
import { ApiError, getAnalysis, getRouteSession, getTrack, importGpx } from './api'
vi.mock('./api', async importOriginal => ({
  ...await importOriginal<typeof import('./api')>(),
  getAnalysis: vi.fn(), getRouteSession: vi.fn(), getTrack: vi.fn(), importGpx: vi.fn(),
}))
const geometry = (id: string) => ({ track_id: id, type: 'FeatureCollection' as const, features: [], metadata: { name: id, start_time: null, end_time: null, bounds: { west: 0, east: 1, south: 0, north: 1 }, waypoints: [], point_count: 0, segment_count: 0, warnings: [] } })
describe('唯一当前轨迹状态', () => {
  beforeEach(() => vi.resetAllMocks())
  it('切换轨迹后几何与分析都使用新 ID；只持久化 ID', async () => {
    const storage = { getItem: vi.fn(), setItem: vi.fn(), removeItem: vi.fn() }
    vi.mocked(getTrack).mockImplementation(async id => geometry(id))
    vi.mocked(getAnalysis).mockResolvedValue({ distance_m: 123 } as Awaited<ReturnType<typeof getAnalysis>>)
    vi.mocked(importGpx).mockResolvedValue({ track_id: 'B' } as Awaited<ReturnType<typeof importGpx>>)
    const state = createCurrentTrack(storage)
    await state.load('A')
    await state.importFile({ name: 'B.gpx' } as File)
    expect(state.route.value?.name).toBe('B')
    expect(getTrack).toHaveBeenLastCalledWith('B')
    expect(getAnalysis).toHaveBeenLastCalledWith('B')
    expect(storage.setItem).toHaveBeenLastCalledWith('hikinggis.currentTrackId.v2', 'B')
  })
  it('后端重启 ID 失效，清除旧数据并提示重新导入', async () => {
    const storage = { getItem: () => 'expired', setItem: vi.fn(), removeItem: vi.fn() }
    vi.mocked(getRouteSession).mockResolvedValue({ active: false })
    const state = createCurrentTrack(storage)
    await state.restore()
    expect(state.route.value).toBeNull()
    expect(state.currentTrackId.value).toBeNull()
    expect(state.error.value).toContain('重新导入')
    expect(storage.removeItem).toHaveBeenCalled()
    await state.revalidate()
    expect(getRouteSession).toHaveBeenCalledTimes(1)
    expect(getTrack).not.toHaveBeenCalled()
    expect(getAnalysis).not.toHaveBeenCalled()
  })
  it('解析或分析新 GPX 失败时保留原路线、ID 与持久化选择', async () => {
    const storage = { getItem: vi.fn(), setItem: vi.fn(), removeItem: vi.fn() }
    vi.mocked(getTrack).mockImplementation(async id => geometry(id))
    vi.mocked(getAnalysis).mockResolvedValue({ distance_m: 123 } as Awaited<ReturnType<typeof getAnalysis>>)
    const state = createCurrentTrack(storage)
    await state.load('A')
    const original = state.route.value
    const replacement = { name: 'B.gpx' } as File
    vi.mocked(importGpx).mockRejectedValueOnce(new Error('GPX XML 格式无效'))
    expect(await state.importFile(replacement)).toBe(false)
    expect(state.importError.value).toBe('GPX XML 格式无效')
    vi.mocked(importGpx).mockResolvedValue({ track_id: 'B' } as Awaited<ReturnType<typeof importGpx>>)
    vi.mocked(getAnalysis).mockRejectedValueOnce(new Error('路线分析失败'))
    expect(await state.importFile(replacement)).toBe(false)
    expect(state.importError.value).toBe('路线分析失败')
    expect(state.error.value).toBe('')
    expect(state.route.value).toBe(original)
    expect(state.currentTrackId.value).toBe('A')
    expect(storage.setItem).toHaveBeenCalledExactlyOnceWith('hikinggis.currentTrackId.v2', 'A')
    expect(storage.removeItem).not.toHaveBeenCalled()
    expect(await state.importFile(replacement)).toBe(true)
    expect(state.currentTrackId.value).toBe('B')
    expect(state.importError.value).toBe('')
  })
  it('有效会话从存储恢复，页面重新可见时保留现有路线；清空后刷新无请求', async () => {
    let stored: string | null = 'A'
    const storage = { getItem: () => stored, setItem: vi.fn(), removeItem: () => { stored = null } }
    vi.mocked(getRouteSession).mockResolvedValue({ active: true })
    vi.mocked(getTrack).mockResolvedValue(geometry('A'))
    vi.mocked(getAnalysis).mockResolvedValue({ distance_m: 123 } as Awaited<ReturnType<typeof getAnalysis>>)
    const state = createCurrentTrack(storage)
    await state.restore()
    expect(state.route.value?.name).toBe('A')
    await state.revalidate()
    expect(getTrack).toHaveBeenCalledTimes(1)
    state.clear()
    expect(state.route.value).toBeNull()
    expect(state.error.value).toBe('')
    await createCurrentTrack(storage).restore()
    expect(getRouteSession).toHaveBeenCalledTimes(2)
  })
  it('非路线过期的错误保留浏览器选择，重启竞态的真 404 清理选择', async () => {
    const storage = { getItem: () => 'A', setItem: vi.fn(), removeItem: vi.fn() }
    const state = createCurrentTrack(storage)
    vi.mocked(getRouteSession).mockRejectedValueOnce(new ApiError('服务异常', 503, 'UNAVAILABLE'))
    await state.restore()
    expect(state.sessionNotice.value).toContain('暂时无法恢复上次路线')
    expect(state.error.value).toBe('')
    expect(storage.removeItem).not.toHaveBeenCalled()
    vi.mocked(getRouteSession).mockResolvedValueOnce({ active: true })
    vi.mocked(getTrack).mockRejectedValueOnce(new ApiError('轨迹不存在', 404, 'TRACK_NOT_FOUND'))
    await state.revalidate()
    expect(state.error.value).toContain('会话已失效')
    expect(storage.removeItem).toHaveBeenCalledOnce()
  })
  it('冷启动失败后重试可恢复存储中的路线', async () => {
    const storage = { getItem: () => 'A', setItem: vi.fn(), removeItem: vi.fn() }
    vi.mocked(getRouteSession).mockRejectedValueOnce(new Error('请求超时'))
      .mockResolvedValueOnce({ active: true })
    vi.mocked(getTrack).mockResolvedValue(geometry('A'))
    vi.mocked(getAnalysis).mockResolvedValue({ distance_m: 123 } as Awaited<ReturnType<typeof getAnalysis>>)
    const state = createCurrentTrack(storage)
    await state.restore()
    expect(state.route.value).toBeNull()
    expect(state.sessionNotice.value).toContain('恢复上次路线')
    expect(storage.removeItem).not.toHaveBeenCalled()
    await state.revalidate()
    expect(state.route.value?.analysis.distance_m).toBe(123)
    expect(state.sessionNotice.value).toBe('')
  })

  it.each([
    new ApiError('服务暂不可用', 503),
    new Error('网络连接失败'),
    new Error('请求超时'),
    new ApiError('接口缺失', 404, 'OTHER'),
  ])('复查临时失败（%s）保留路线、指标和 ID，明确失效才清空', async failure => {
    const storage = { getItem: vi.fn(), setItem: vi.fn(), removeItem: vi.fn() }
    vi.mocked(getTrack).mockResolvedValue(geometry('A'))
    vi.mocked(getAnalysis).mockResolvedValue({ distance_m: 123 } as Awaited<ReturnType<typeof getAnalysis>>)
    vi.mocked(getRouteSession).mockRejectedValueOnce(failure)
      .mockResolvedValueOnce({ active: true }).mockResolvedValueOnce({ active: false })
    const state = createCurrentTrack(storage)
    await state.load('A')
    const original = state.route.value
    await state.revalidate()
    expect(state.route.value).toBe(original)
    expect(state.route.value?.analysis.distance_m).toBe(123)
    expect(state.currentTrackId.value).toBe('A')
    expect(state.error.value).toBe('')
    expect(state.sessionNotice.value).toContain('已保留当前路线')
    expect(storage.removeItem).not.toHaveBeenCalled()
    await state.revalidate()
    expect(state.route.value).toBe(original)
    expect(state.sessionNotice.value).toBe('')
    expect(getTrack).toHaveBeenCalledOnce()
    await state.revalidate()
    expect(state.route.value).toBeNull()
    expect(state.currentTrackId.value).toBeNull()
    expect(state.error.value).toContain('重新导入')
    expect(storage.removeItem).toHaveBeenCalledOnce()
  })

  it('复查去重，晚到的失效响应不影响新导入路线', async () => {
    let resolveCheck!: (response: { active: boolean }) => void
    vi.mocked(getRouteSession).mockImplementationOnce(() => new Promise(resolve => { resolveCheck = resolve }))
    vi.mocked(getTrack).mockImplementation(async id => geometry(id))
    vi.mocked(getAnalysis).mockResolvedValue({ distance_m: 123 } as Awaited<ReturnType<typeof getAnalysis>>)
    vi.mocked(importGpx).mockResolvedValue({ track_id: 'B' } as Awaited<ReturnType<typeof importGpx>>)
    const state = createCurrentTrack()
    await state.load('A')
    const delayed = state.revalidate()
    await state.revalidate()
    expect(getRouteSession).toHaveBeenCalledOnce()
    expect(state.checkingSession.value).toBe(true)
    expect(state.loading.value).toBe(false)
    expect(await state.importFile({ name: 'B.gpx' } as File)).toBe(true)
    resolveCheck({ active: false })
    await delayed
    expect(state.currentTrackId.value).toBe('B')
    expect(state.route.value?.name).toBe('B')
    expect(state.sessionNotice.value).toBe('')
  })

  it('较旧异步响应不覆盖新路线', async () => {
    let resolveA!: (value: ReturnType<typeof geometry>) => void
    vi.mocked(getTrack).mockImplementation(id => id === 'A' ? new Promise(resolve => { resolveA = resolve }) : Promise.resolve(geometry(id)))
    vi.mocked(getAnalysis).mockResolvedValue({ distance_m: 123 } as Awaited<ReturnType<typeof getAnalysis>>)
    const state = createCurrentTrack()
    const a = state.load('A')
    await state.load('B')
    resolveA(geometry('A'))
    await a
    expect(state.route.value?.name).toBe('B')
  })
  it('正确读取空段、Point 和 LineString，保留段号且不连接独立点', async () => {
    vi.mocked(getTrack).mockResolvedValue({ ...geometry('mixed'), features: [
      { type: 'Feature', properties: { segment_index: 0, point_count: 0 }, geometry: null },
      { type: 'Feature', properties: { segment_index: 1, point_count: 1 }, geometry: { type: 'Point', coordinates: [0, 0, 100] } },
      { type: 'Feature', properties: { segment_index: 2, point_count: 2 }, geometry: { type: 'LineString', coordinates: [[1, 1], [1.001, 1]] } },
    ] })
    vi.mocked(getAnalysis).mockResolvedValue({ distance_m: 111 } as Awaited<ReturnType<typeof getAnalysis>>)
    const state = createCurrentTrack()
    await state.load('mixed')
    expect(state.route.value?.segments).toEqual([
      { segment_index: 0, coordinates: [] }, { segment_index: 1, coordinates: [[0, 0]] },
      { segment_index: 2, coordinates: [[1, 1], [1.001, 1]] },
    ])
    expect(state.error.value).toBe('')
  })
})
