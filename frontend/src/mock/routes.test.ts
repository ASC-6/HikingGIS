import { describe, expect, it } from 'vitest'
import app from '../App.vue?raw'
import page from '../components/RouteAnalysis.vue?raw'

describe('旧演示数据入口回归保护', () => {
  it('页面不再引用预设演示数据', () => {
    expect(app).not.toMatch(/getDemo|loadExample|mock\/routes|services\/demoData/)
  })
  it('分析页不再请求固定武功山接口', () => {
    expect(page).not.toMatch(/getLocalRoute|\/api\/local-route/)
  })
})
