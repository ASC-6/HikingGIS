import type { DrapedTrack } from './api'

// Only the camera target uses this vertical midpoint. Never substitute GPX heights.
export function drapedViewHeight(track?: Pick<DrapedTrack, 'segments'>) {
  let low = Infinity, high = -Infinity
  for (const run of track?.segments ?? []) {
    for (const [, , h] of run.coordinates) {
      if (!Number.isFinite(h)) continue
      low = Math.min(low, h)
      high = Math.max(high, h)
    }
  }
  return low <= high ? (low + high) / 2 : 0
}

export function sceneBackdrop(dem: boolean, preview: boolean, loading: boolean, photo: boolean, onGlobe: boolean) {
  if (preview) return '本地 DEM 预览 · 路线正在贴地'
  if (dem) return photo && !onGlobe ? '本地 DEM · 本地影像贴地' : '本地 DEM'
  if (photo && onGlobe) return '本地影像 · 椭球背景'
  return (loading ? '正在加载地表 · ' : '') + '离线概览底图，近景不提供细节'
}

export function createSceneCameraIntent() {
  let userControlsView = false
  return {
    routeChanged() { userControlsView = false },
    recordUserView() { userControlsView = true },
    allowsAutomaticFit() { return !userControlsView },
  }
}

export function showSceneProfileCursor(flightActive: boolean, perspective: 'follow' | 'first-person') {
  return !flightActive || perspective === 'follow'
}
