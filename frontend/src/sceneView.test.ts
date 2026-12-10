import { describe, expect, it, vi } from 'vitest'
import { createSceneCameraIntent, showSceneProfileCursor } from './sceneView'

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
