import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createCurrentTrack } from './currentTrack'
import { getAnalysis, getTrack, importGpx } from './api'
vi.mock('./api', () => ({ getAnalysis: vi.fn(), getTrack: vi.fn(), importGpx: vi.fn() }))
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
    vi.mocked(getTrack).mockRejectedValue(new Error('轨迹不存在，请重新导入'))
    vi.mocked(getAnalysis).mockRejectedValue(new Error('轨迹不存在，请重新导入'))
    const state = createCurrentTrack(storage)
    await state.restore()
    expect(state.route.value).toBeNull()
    expect(state.currentTrackId.value).toBeNull()
    expect(state.error.value).toContain('重新导入')
    expect(storage.removeItem).toHaveBeenCalled()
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
