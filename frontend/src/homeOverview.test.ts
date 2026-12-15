import { createSSRApp, effectScope, nextTick, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { describe, expect, it, vi } from 'vitest'
import HomeOverview from './components/HomeOverview.vue'
import { useHomeDemStatus } from './homeDemStatus'
import { getCatalogStatus, type CatalogStatus, type LocalRoute } from './api'

vi.mock('./api', () => ({ getCatalogStatus: vi.fn() }))

const route = {
  name: '合成测试路线', point_count: 1250,
  start_time: null, end_time: null, bounds: { west: 0, east: 1, south: 0, north: 1 }, waypoints: [],
  segments: [{ segment_index: 0, coordinates: [] }, { segment_index: 1, coordinates: [] }],
  analysis: { distance_m: 12345, ascent_m: 678 } as LocalRoute['analysis'],
} satisfies LocalRoute
const render = (value: LocalRoute | null) => renderToString(createSSRApp(HomeOverview, { route: value, loading: false, error: '' }))

describe('首页真实路线工作台', () => {
  it('空状态不制造示例路线和指标，未开放模块明确禁用', async () => {
    const html = await render(null)
    expect(html).toContain('还没有导入路线')
    expect(html).not.toContain('home-route-metrics')
    expect(html).not.toContain('合成测试路线')
    expect(html.match(/disabled/g)).toHaveLength(1)
    expect(html).toContain('打开遥感数据')
    expect(html).toContain('在线下载需单独授权')
    expect(html).toContain('分析成果的统一导出尚未开放')
    expect(html.indexOf('home-terrain')).toBeLessThan(html.indexOf('home-workspace'))
    expect(html.match(/导入 GPX 路线/g)).toHaveLength(1)
    expect(html).not.toContain('选择 GPX 文件')
    expect(html).toContain('打开三维场景')
    const entrance = html.split('aria-labelledby="home-landscape-analysis"')[1].split('</article>')[0]
    expect(entrance).toContain('打开景观分析')
    expect(entrance).not.toContain('disabled')
    expect(entrance).toContain('role="status"')
    expect(html).not.toContain('canvas')
  })
  it('使用真实分析字段进行单位展示，并保留点数和段数', async () => {
    const html = await render(route)
    expect(html).toContain('合成测试路线')
    expect(html).toContain('12.35')
    expect(html).toContain('678')
    expect(html).toContain('1,250')
    expect(html).toMatch(/2 <small[^>]*>段/)
    expect(html).toContain('继续路线分析')
    expect(html.match(/更换 GPX 路线/g)).toHaveLength(1)
  })
  it('缺失爬升显示缺失状态，真实零爬升保留为零', async () => {
    const missing = await render({ ...route, analysis: { ...route.analysis, ascent_m: null } })
    expect(missing).toContain('暂无数据')
    const zero = await render({ ...route, analysis: { ...route.analysis, ascent_m: 0 } })
    expect(zero).not.toContain('暂无数据')
    expect(zero).toMatch(/0 <small[^>]*>m/)
  })
})


it('回首页刷新登记状态并忽略过期请求，读取失败时移除旧的已登记结论', async () => {
  const active = ref(true)
  let late!: (value: CatalogStatus) => void
  const lookup = vi.mocked(getCatalogStatus)
  lookup.mockReset().mockResolvedValueOnce({ available: false })
    .mockImplementationOnce(() => new Promise(resolve => { late = resolve }))
    .mockResolvedValueOnce({ available: true, dem_count: 2 })
    .mockRejectedValueOnce(new Error('读取失败'))
  const scope = effectScope()
  const state = scope.run(() => useHomeDemStatus(() => active.value))!
  const settle = async () => { await Promise.resolve(); await Promise.resolve(); await nextTick() }
  const visit = async () => { active.value = false; active.value = true; await settle() }
  try {
    await settle()
    expect(state.value).toBe('missing')
    await visit()
    expect(state.value).toBe('checking')
    await visit()
    expect(state.value).toBe('registered')
    late({ available: true, dem_count: 0 })
    await settle()
    expect(state.value).toBe('registered')
    await visit()
    expect(state.value).toBe('unknown')
  } finally { scope.stop() }
})
