<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import 'cesium/Build/Cesium/Widgets/widgets.css'
import type { Viewer } from 'cesium'
import { getDemStatus, type DemStatus } from '../api'

const host = ref<HTMLDivElement | null>(null)
const error = ref('')
const dem = ref<DemStatus | null>(null)
const demError = ref('')
let viewer: Viewer | undefined
let disposed = false
let observer: globalThis.ResizeObserver | undefined

async function initialize() {
  try {
    const C = await import('cesium')
    if (disposed || !host.value) return
    viewer = new C.Viewer(host.value, {
      baseLayer: false, baseLayerPicker: false, terrainProvider: new C.EllipsoidTerrainProvider(),
      geocoder: false, homeButton: false, sceneModePicker: false, navigationHelpButton: false,
      animation: false, timeline: false, fullscreenButton: false, selectionIndicator: false,
      infoBox: false, requestRenderMode: true, maximumRenderTimeChange: Infinity,
      showRenderLoopErrors: false,
    })
    const current = viewer
    current.camera.setView({ destination: C.Cartesian3.fromDegrees(105, 30, 22000000) })
    current.scene.renderError.addEventListener(() => {
      error.value = '三维渲染失败，请检查浏览器硬件加速后重新进入本模块。二维路线分析仍可使用。'
      current.useDefaultRenderLoop = false
    })
    observer = new globalThis.ResizeObserver(() => { if (!current.isDestroyed()) { current.resize(); current.scene.requestRender() } })
    observer.observe(host.value)
    const provider = await C.TileMapServiceImageryProvider.fromUrl(C.buildModuleUrl('Assets/Textures/NaturalEarthII/'), {
      maximumLevel: 2, credit: 'Natural Earth II · public domain',
    })
    if (!disposed && !current.isDestroyed()) { current.imageryLayers.addImageryProvider(provider); current.scene.requestRender() }
  } catch {
    if (!disposed) error.value = '三维背景初始化失败。请检查 WebGL 与本地 Cesium 资源；可继续使用二维路线分析。'
  }
}
function resetView() {
  if (!viewer || viewer.isDestroyed()) return
  void import('cesium').then(C => {
    if (!disposed && viewer && !viewer.isDestroyed()) viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(105, 30, 22000000), duration: .8 })
  })
}
onMounted(() => {
  void initialize()
  void getDemStatus().then(status => { if (!disposed) dem.value = status }).catch(cause => { if (!disposed) demError.value = cause instanceof Error ? cause.message : '无法读取 DEM 状态' })
})
onBeforeUnmount(() => { disposed = true; observer?.disconnect(); if (viewer && !viewer.isDestroyed()) viewer.destroy(); viewer = undefined })
</script>

<template>
  <main
    class="professional-scene"
    aria-label="专业三维场景"
  >
    <header class="scene-heading">
      <div><h2>三维场景</h2><p>独立浏览地球，可拖动旋转、滚轮缩放。当前使用椭球表面。</p></div><button @click="resetView">
        复位视角
      </button>
    </header>
    <div class="scene-grid">
      <div
        ref="host"
        class="scene-viewer"
        aria-label="独立 Cesium 三维地球"
      />
      <aside class="scene-data">
        <h3>地形数据状态</h3>
        <p v-if="!dem && !demError">
          正在检查本地 DEM…
        </p>
        <p
          v-if="demError"
          role="alert"
        >
          {{ demError }}
        </p>
        <template v-if="dem">
          <p>{{ dem.message }}</p>
          <dl v-if="dem.available">
            <dt>来源</dt><dd>{{ dem.source }}</dd><dt>许可</dt><dd>{{ dem.license }}</dd><dt>坐标系</dt><dd>{{ dem.crs }}</dd><dt>高程基准</dt><dd>{{ dem.vertical_datum }}</dd>
          </dl>
          <p>{{ dem.available ? '后端 DEM 可用；本场景尚未将 GeoTIFF 转为地形服务，当前仍显示椭球。' : '尚无已核实的真实 DEM，暂不能展示真实地形起伏或开展 TIN 验证。' }}</p>
        </template>
        <p>背景：本地 Natural Earth II（公共领域）。仅作全球底图，非 DEM，也不代表当前遥感影像。</p>
        <p>此场景与首页独立；GPX 分析仍在二维路线分析模块。</p>
        <p
          v-if="error"
          role="alert"
          class="scene-error"
        >
          {{ error }}
        </p>
      </aside>
    </div>
  </main>
</template>

<style scoped>
.professional-scene{padding:24px;color:#243a31}.scene-heading{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:16px}.scene-heading h2{margin:0 0 8px}.scene-heading p{margin:0;color:#596d63}.scene-grid{display:grid;grid-template-columns:minmax(0,1fr) 290px;gap:18px}.scene-viewer{height:calc(100dvh - 200px);min-height:440px;background:#0c1722;overflow:hidden;border-radius:16px}.scene-data{padding:20px;background:#fafcf9;border-radius:12px;min-width:0}.scene-data p{font-size:13px;overflow-wrap:anywhere}.scene-data dd{margin:0 0 10px;overflow-wrap:anywhere}.scene-error{color:#94452e}.scene-viewer :deep(.cesium-viewer),.scene-viewer :deep(.cesium-viewer-cesiumWidgetContainer),.scene-viewer :deep(.cesium-widget),.scene-viewer :deep(canvas){width:100%;height:100%}.scene-viewer :deep(.cesium-widget-credits){position:absolute;bottom:0}.scene-viewer{position:relative}@media(max-width:800px){.professional-scene{padding:12px}.scene-grid{grid-template-columns:1fr}.scene-viewer{height:55vh;min-height:340px}.scene-heading{align-items:flex-start}.scene-heading p{font-size:13px}}
</style>
