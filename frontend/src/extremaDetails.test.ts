import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { describe, expect, it } from 'vitest'
import ExtremaDetails from './components/ExtremaDetails.vue'
import type { ProfilePoint } from './api'

const point: ProfilePoint = {
  distance_m: 0, segment_index: 0, lon: 114, lat: 27, elevation_m: 100, slope_pct: null,
  location: { method: 'original_point', segment_index: 0, segment_distance_m: 0, segment_start_m: 0,
    segment_end_m: 20, left_point_index: 0, right_point_index: 0, fraction: 0, left_distance_m: 0, right_distance_m: 0 },
}

describe('fixed extrema information', () => {
  it('renders both cards before any interaction, even at the same distance', async () => {
    const html = await renderToString(createSSRApp(ExtremaDetails, { highest: point, lowest: { ...point, elevation_m: 90 } }))
    expect(html).toContain('最高点固定详情')
    expect(html).toContain('最低点固定详情')
    expect(html).toContain('100.0 m')
    expect(html).toContain('90.0 m')
    expect(html.match(/114\.000000°/g)).toHaveLength(2)
    expect(html.match(/第 1 段/g)).toHaveLength(2)
    expect(html).toContain('坐标对应同段原始 GPX 点')
    expect(html.match(/popover="manual"/g)).toHaveLength(2)
    expect(html).toContain('最高点说明')
    expect(html).toContain('最低点说明')
  })
  it('keeps both missing states visible without manufacturing values', async () => {
    const html = await renderToString(createSSRApp(ExtremaDetails, { highest: null, lowest: null }))
    expect(html.match(/暂无可用高程极值/g)).toHaveLength(2)
    expect(html).not.toContain('0.000 km')
  })
  it('preserves the existing coordinate provenance failure explanation', async () => {
    const html = await renderToString(createSSRApp(ExtremaDetails, { highest: { ...point, location: undefined }, lowest: point }))
    expect(html).toContain('缺少距离位置溯源，请重新加载路线')
    expect(html.match(/114\.000000°/g)).toHaveLength(1)
  })
})
