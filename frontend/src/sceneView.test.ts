import { describe, expect, it, vi } from 'vitest'
import { createSceneCameraIntent, drapedViewHeight, sceneBackdrop, showSceneProfileCursor } from './sceneView'

describe('离线地表和自动取景', () => {
  it('只用贴地点的有效高程范围，不合并分段', () => {
    expect(drapedViewHeight({ segments: [
      { segment_index: 0, coordinates: [[1, 1, 300], [1, 1, 400]] },
      { segment_index: 1, coordinates: [[2, 2, 1800], [2, 2, NaN]] },
    ] })).toBe(1050)
    expect(drapedViewHeight()).toBe(0)
    expect(drapedViewHeight({ segments: [] })).toBe(0)
  })
  it('底图与加载中的地表不冒充贴地完成', () => {
    expect(sceneBackdrop(false, false, false, false, false)).toContain('离线概览底图，近景不提供细节')
    expect(sceneBackdrop(false, false, true, false, false)).toContain('正在加载地表')
    expect(sceneBackdrop(false, true, true, false, false)).toContain('路线正在贴地')
  })
  it('分清地表、贴图和椭球影像', () => {
    expect(sceneBackdrop(true, false, false, false, false)).toBe('本地 DEM')
    expect(sceneBackdrop(true, false, false, true, false)).toContain('影像贴地')
    expect(sceneBackdrop(false, false, false, true, true)).toBe('本地影像 · 椭球背景')
  })
})

describe('DEM 加载期间的相机取景', () => {
  it.each(['点击剖面', '点击特征点', '拖动', '缩放'])('%s 后异步加载完成时保留视角', async () => {
    const camera = createSceneCameraIntent()
    const fitRoute = vi.fn()
    const surfaceLoaded = Promise.resolve().then(() => {
      if (camera.allowsAutomaticFit()) fitRoute()
    })
    camera.recordUserView()
    await surfaceLoaded
    expect(fitRoute).not.toHaveBeenCalled()
  })

  it('未操作时异步加载完成仍取景，换路线时恢复自动取景', async () => {
    const camera = createSceneCameraIntent()
    const fitRoute = vi.fn()
    await Promise.resolve().then(() => {
      if (camera.allowsAutomaticFit()) fitRoute()
    })
    expect(fitRoute).toHaveBeenCalledOnce()
    camera.recordUserView()
    expect(camera.allowsAutomaticFit()).toBe(false)
    camera.routeChanged()
    expect(camera.allowsAutomaticFit()).toBe(true)
  })
})

describe('三维剖面游标点和引线', () => {
  it('仅在当前沿线飞行视角为第一人称时隐藏', () => {
    expect(showSceneProfileCursor(false, 'first-person')).toBe(true)
    expect(showSceneProfileCursor(true, 'first-person')).toBe(false)
    expect(showSceneProfileCursor(true, 'follow')).toBe(true)
    expect(showSceneProfileCursor(false, 'follow')).toBe(true)
  })
})
