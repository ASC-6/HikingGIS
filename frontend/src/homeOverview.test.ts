import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { describe, expect, it } from 'vitest'
import HomeOverview from './components/HomeOverview.vue'
import type { LocalRoute } from './api'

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
    expect(html.match(/disabled/g)).toHaveLength(2)
    expect(html).toMatch(/<button[^>]*class="home-module-link"[^>]*>\s*打开景观分析\s*<\/button>/)
    expect(html).toContain('打开三维场景')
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
    expect(html).toContain('更换 GPX')
  })
  it('缺失爬升显示缺失状态，真实零爬升保留为零', async () => {
    const missing = await render({ ...route, analysis: { ...route.analysis, ascent_m: null } })
    expect(missing).toContain('暂无数据')
    const zero = await render({ ...route, analysis: { ...route.analysis, ascent_m: 0 } })
    expect(zero).not.toContain('暂无数据')
    expect(zero).toMatch(/0 <small[^>]*>m/)
  })
})
