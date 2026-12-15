<script setup lang="ts">
import ReviewSample from './ReviewSample.vue'
import TiandituKeyControls from './TiandituKeyControls.vue'
import { basemapKey, selectBasemap } from '../tiandituKeyStore'
import { meshBasemap } from '../meshBasemap'
import SceneViewshed from './SceneViewshed.vue'
import SceneLocalAnalysis, { type FactorTexture } from './SceneLocalAnalysis.vue'
import { sharedAnalysis } from '../analysisSession'
import type { LandscapeCorridor } from '../api'
import { createOnlineBaseSession, type OnlinePhase } from '../onlineBaseSession'
import type { UrlTemplateImageryProvider } from 'cesium'
import { TDT_ATTRIBUTION, TDT_MAX_LEVEL, tiandituTileTemplate } from '../tiandituOnlineBase'
import { alignCover, commonGrid, type CommonGrid, type AlignedLayer, type LandscapeViewshed } from '../api'
import { checkLayer, decodedGrid, type SurfaceMode } from '../displayGrid'
import { fitLocalGrid } from '../fitLocalGrid'
import SceneMapLegend, { type MapKey } from './SceneMapLegend.vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, useId, watch } from 'vue'
import 'cesium/Build/Cesium/Widgets/widgets.css'
import { Cartesian2, ArcType, BoundingSphere, Cartesian3, Cartographic, Color, ConstantPositionProperty, ConstantProperty, HeadingPitchRange, Matrix4, Math as CesiumMath, Rectangle, type Entity, type ImageryLayer, type Viewer } from 'cesium'
import { ApiError, alignImagery, getDemStatus, getTinData, getTerrainCandidates, getCatalogProducts, getDemSurface, getTerrainChunk, getDrapedTrack, queryTerrainElevation, createTerrainGrid, getLocalImagery, localImageryUrl, type DemCandidate, type DemStatus, type DrapedTrack, type LocalImageryStatus, type ProfilePoint } from '../api'
import { createTinLayer, parseTin, type TinData } from '../tinLayer'
import { createDemSurfaceLayer, parseDemSurface, type DemSurface } from '../demSurfaceLayer'
import { createDrapedRouteLayer, PRIMARY_ROUTE_COLOR, REFERENCE_ROUTE_COLOR, type SceneRouteFeature } from '../drapedRouteLayer'
import { buildSlopeSections, createSceneRouteModel, NO_SLOPE_COLOR, type SceneRouteModel } from '../sceneRouteModel'
import { pickedProfile, pickedRoutePosition, sceneClickAction } from '../scenePick'
import { SLOPE_COLORS } from '../chartModel'
import { getLandscapeArtifacts, getSceneLandscapeArtifact, type LandscapeArtifact, type SceneLandscapeResult } from '../api'
import { boundsOverlap, landscapeOverlayIssue, sceneLandscapeSelection, sceneLandscapeTexture } from '../sceneLandscape'
import { viewshedObserver } from '../landscapeLayers'
import { getViewpoints, type LineOfSightResult, type ViewpointFeature } from '../api'
import { drawSightResult, sightKeys, sightSections } from '../sceneLineOfSight'
import { advanceFlightDistance, createFlightPath, DEFAULT_FLIGHT_HEIGHT, easeFlightHeight, flightDistanceForVertex, flightFrame, followFlightCamera, type FlightHeight, type FlightPath, type FlightSpeed } from '../sceneFlight'
import { createSceneCameraIntent, drapedViewHeight, sceneBackdrop, showSceneProfileCursor } from '../sceneView'
import { parseQueryCoordinates } from '../terrainCoordinates'
import { createTexturedDemSurfaceLayer } from '../texturedDemSurfaceLayer'
import DataCatalog from './DataCatalog.vue'
import WorkbenchCard from './WorkbenchCard.vue'
import MetricHelp from './MetricHelp.vue'
import { currentTrack } from '../currentTrack'
import { automaticDem, extendMeshBounds, hasRouteCoverage } from '../sceneTerrain'
import type { MapBounds } from '../routeMap'
import { getCatalogImagery } from '../api'
import { recommendImagery, imageryAvailabilityLabels, imageryIsReady, imageryMatchesRoute, publicAOIId, sceneSelections, type DisplayProduct } from '../sentinel'
import MapWorkbench from './MapWorkbench.vue'
import SceneProfilePanel from './SceneProfilePanel.vue'
import SceneLineOfSight from './SceneLineOfSight.vue'
import SceneFlightPanel from './SceneFlightPanel.vue'

defineEmits<{ analysis: []; landscape: [] }>()
const host = ref<HTMLDivElement | null>(null)
const sceneTabId = useId()
const sceneTabs = [
  { id: 'layers', label: '图层' },
  { id: 'terrain', label: '地形' },
  { id: 'analysis', label: '分析' },
] as const
type SceneTab = (typeof sceneTabs)[number]['id']
const sceneTab = ref<SceneTab>('layers')
function activateSceneTab(id: SceneTab, focus = false) {
  if (id !== 'analysis') { if (pickingView.value) viewPanel.value?.cancel(); losPanel.value?.cancel() }
  const changed = sceneTab.value !== id
  sceneTab.value = id
  if (changed || focus) void nextTick(() => {
    const tab = document.getElementById(sceneTabId + '-tab-' + id)
    const sidebar = tab?.closest('.gis-sidebar')
    if (changed && sidebar) sidebar.scrollTop = 0
    if (focus) tab?.focus()
  })
}
function sceneTabKey(event: globalThis.KeyboardEvent, index: number) {
  const next = event.key === 'ArrowRight' ? (index + 1) % sceneTabs.length
    : event.key === 'ArrowLeft' ? (index + sceneTabs.length - 1) % sceneTabs.length
      : event.key === 'Home' ? 0 : event.key === 'End' ? sceneTabs.length - 1 : -1
  if (next === -1) return
  event.preventDefault()
  activateSceneTab(sceneTabs[next].id, true)
}
const viewerReady = ref(false)
const activeTrackId = computed(() => currentTrack.route.value ? currentTrack.currentTrackId.value : null)
const imageryKey = computed(() => activeTrackId.value ?? publicAOIId)
const currentRouteName = computed(() => currentTrack.route.value?.name)
const productId = ref('')
const products = ref<DisplayProduct[]>([])
const selectedImagery = computed(() => products.value.find(item => item.id === productId.value))
const selectedImageryReady = computed(() => selectedImagery.value && imageryIsReady(selectedImagery.value))
const imageryCatalogError = ref('')
let libraryRequest = 0
let libraryReady: Promise<void> | undefined
let activeImageryId: string | undefined
let imageryRequest = 0
const error = ref('')
const dem = ref<DemStatus | null>(null)
const demError = ref('')
const tinError = ref('')
const tinLoading = ref(false)
const tinVisible = ref(false)
const tinStats = ref<TinData['stats'] | null>(null)
const candidates = ref<DemCandidate[]>([])
const matchMessage = ref('导入路线后可检查本地 DEM 覆盖。')
const bufferM = ref(3000)
const surfaceDetails = ref('')
const surfaceError = ref('')
const surfaceLoading = ref(false)
const previewingSurface = ref(false)
const gridLoading = ref(false)
const gridMessage = ref('')
const imagery = ref<LocalImageryStatus | null>(null)
const imageryMessage = ref('本地遥感影像尚未加载。')
const imageryVisible = ref(false)
const imageryOpacity = ref(1)
const imageryLoading = ref(false)
const surfaceVisible = ref(false)
const routeVisible = ref(true)
const startVisible = ref(true)
const endVisible = ref(true)
const featuresVisible = ref(true)
const missingFeatureHeights = ref<string[]>([])
const colorMode = ref<'slope' | 'single'>('single')
const selectedProfile = ref<ProfilePoint | null>(null)
const activeFeatureLabel = ref('')
const profilePositionNote = ref('')
const profilePanel = ref<InstanceType<typeof SceneProfilePanel> | null>(null)
const slopeLegend = [
  { color: SLOPE_COLORS.uphill, label: '上坡' },
  { color: SLOPE_COLORS.level, label: '平路' },
  { color: SLOPE_COLORS.downhill, label: '下坡' },
  { color: NO_SLOPE_COLOR, label: '无有效坡度' },
]
const selectedDatasetId = ref<string | null>(null)
const selectedSourceHash = ref<string | null>(null)
const terrainStatus = computed(() => {
  if (surfaceError.value) return surfaceError.value
  if (selectedDatasetId.value) return activeTrackId.value ? '本地 DEM 与贴地路线已加载。' : '本地 DEM 已加载。'
  if (previewingSurface.value) return '本地 DEM 已显示，正在计算贴地路线。'
  if (surfaceLoading.value) return '已匹配本地 DEM，正在加载地表。'
  return matchMessage.value
})
const rgbGrid = shallowRef<AlignedLayer | null>(null)
const coverGrid = shallowRef<Awaited<ReturnType<typeof alignCover>> | null>(null)
const common = shallowRef<CommonGrid | null>(null)
const cover = computed(() => coverGrid.value?.dataset)
const showCover = ref(false)
const coverStrength = ref(55)
const coverStatus = ref('')
const coverBusy = ref(false)
const gridBusy = ref(false)
const gridNote = ref('')
const chunked = ref(false)
const pickingView = ref(false)
const viewPanel = ref<InstanceType<typeof SceneViewshed>>()
const gridMode = computed<SurfaceMode>(() => showCover.value ? (imageryVisible.value ? 'compare' : 'cover')
  : imageryVisible.value ? 'rgb' : 'dem')
const gridLocked = computed(() => gridBusy.value || imageryLoading.value || coverBusy.value || surfaceLoading.value)
const coverAlpha = computed(() => !showCover.value ? 0 : imageryVisible.value ? coverStrength.value / 100 : 1)
const gridAvailable = computed(() => !!selectedDatasetId.value && surfaceVisible.value && !chunked.value)
const gridSummary = computed(() => {
  const rgb = rgbGrid.value, cls = coverGrid.value
  const pct = (value: number) => value.toFixed(2) + '%'
  return [rgb && '真彩 ' + pct(rgb.coverage_pct), cls && '分类 ' + pct(cls.coverage_pct),
    common.value && '共同 ' + pct(common.value.coverage_pct)].filter(Boolean).join('　')
})
watch(coverAlpha, alpha => imageryLayer?.setCoverOpacity(alpha))
async function measureIntersection() {
  const rgb = rgbGrid.value, cls = coverGrid.value
  common.value = null
  if (!rgb || !cls) return
  try {
    const result = await commonGrid(rgb.key, cls.key)
    if (rgbGrid.value !== rgb || coverGrid.value !== cls) return
    if (result.grid_sha256 !== rgb.grid_sha256 || result.grid_sha256 !== cls.grid_sha256) throw new Error()
    common.value = result
    if (!result.shared_pixels) gridNote.value = '三层没有共同有效像元，保留完整地表。'
  } catch {
    if (rgbGrid.value === rgb && coverGrid.value === cls) gridNote.value = '无法核验共同覆盖，请重新加载本机图层。'
  }
}
async function loadCover() {
  const id = selectedDatasetId.value, version = surfaceVersion, current = viewer
  if (!id || !current || !surfaceLayer || !loadedSurface || chunked.value || coverGrid.value) return
  coverBusy.value = true
  coverStatus.value = '正在按当前 DEM 核验地类…'
  try {
    const grid = await alignCover(id)
    if (version !== surfaceVersion || disposed) return
    checkLayer(grid, id, selectedSourceHash.value, rgbGrid.value)
    if (grid.dataset.classes.length !== 11) throw new Error('WorldCover 图例不完整。')
    const canvas = await decodedGrid(grid)
    if (version !== surfaceVersion || disposed || current.isDestroyed()) return
    const layer = ensureTexturedSurface(current, loadedSurface)
    layer.setCover(canvas, grid.display_bounds)
    layer.setCoverOpacity(coverAlpha.value)
    coverGrid.value = grid
    coverStatus.value = '分类与 DEM 同网格 · 最近邻 · 未分类处透明'
    await measureIntersection()
  } catch (error) {
    if (!disposed && version === surfaceVersion) coverStatus.value = error instanceof Error ? error.message : '无法显示本地分类。'
  } finally {
    if (version === surfaceVersion) coverBusy.value = false
  }
}
async function chooseSurface(mode: SurfaceMode | 'fit') {
  if (!gridAvailable.value || gridLocked.value) return
  const version = surfaceVersion
  const stale = () => disposed || surfaceVersion !== version || !gridAvailable.value
  const needCover = mode === 'cover' || mode === 'compare' || mode === 'fit'
  const needImage = mode === 'rgb' || mode === 'compare' || mode === 'fit'
  gridBusy.value = true
  gridNote.value = ''
  try {
    await libraryReady
    if (stale()) return
    if (needCover && !coverGrid.value) {
      await loadCover()
      if (stale()) return
      if (!coverGrid.value) { gridNote.value = coverStatus.value; return }
    }
    if (needImage && !rgbGrid.value) {
      await loadImagery(productId.value, false, true)
      if (stale()) return
      if (!rgbGrid.value) { gridNote.value = imageryMessage.value; return }
    }
    if (mode === 'fit') {
      if (!common.value) await measureIntersection()
      if (stale()) return
      if (common.value?.bounds) fitGrid(common.value.bounds)
      return
    }
    imageryVisible.value = needImage
    showCover.value = needCover
    if (needImage && imageryOpacity.value === 0) imageryOpacity.value = 1
    if (mode === 'compare' && (coverStrength.value === 0 || coverStrength.value === 100)) coverStrength.value = 55
  } finally { if (version === surfaceVersion) gridBusy.value = false }
}
function fitGrid(bounds?: MapBounds) {
  if (!viewer || !loadedSurface || !loadedBounds || viewer.isDestroyed()) return
  pauseFlight()
  if (!fitLocalGrid(viewer, loadedSurface, bounds ?? loadedBounds)) {
    gridNote.value = '有效地表顶点不足，保留当前视角。'
  } else {
    gridNote.value = ''
    cameraIntent.recordUserView()
  }
}
function displayView(v: LandscapeViewshed|null) {
  if (v) {
    overlayVisible.value = true
    surfaceVisible.value = true
    overlaySelection.value = {kind:'viewshed',result:v}
  } else if (overlaySelection.value?.kind==='viewshed' && 'area_m2' in overlaySelection.value.result) overlaySelection.value=null
}

const overlaySelection = shallowRef<SceneLandscapeResult | null>(sceneLandscapeSelection.value)
const overlayVisible = ref(true)
const overlayOpacity = ref(.65)
const overlayMessage = ref('')
const imageryProvenance = computed(() => {
  const item = imagery.value
  if (!item) return undefined
  return [
    item.source, item.scene_id, item.acquired_on && '成像 ' + item.acquired_on,
    item.downloaded_on && '获取 ' + item.downloaded_on,
    item.archived_on && '归档 ' + item.archived_on,
    item.resolution_m != null && item.resolution_m + ' m',
    item.original_crs ? item.crs + '（源 ' + item.original_crs + '）' : item.crs,
    item.license, item.attribution,
  ].filter(Boolean).join(' · ')
})
const overlayLegend = ref<Array<{ label: string; color: string }>>([])
const overlayNote = ref('')
const localPanel = ref<InstanceType<typeof SceneLocalAnalysis>>()
const factorLayer = shallowRef<FactorTexture | null>(null)
const factorStrength = ref(1)
const hideThemes = ref(false)
const sightLegend = shallowRef<MapKey | null>(null)
const hasThemes = computed(() => !!factorLayer.value || (overlayVisible.value && !!overlayLegend.value.length))
const liveCorridor = shallowRef<LandscapeCorridor | null>(null)
const corridorActive = computed(() => !!liveCorridor.value && overlaySelection.value?.result === liveCorridor.value &&
  overlayVisible.value && surfaceVisible.value && overlayLegend.value.length > 0)
function displayFactor(value: FactorTexture | null) {
  factorLayer.value = null
  imageryLayer?.clearFactor()
  if (!value || !gridAvailable.value || !viewer || !loadedSurface || viewer.isDestroyed()) return
  const layer = ensureTexturedSurface(viewer, loadedSurface)
  hideThemes.value = false
  layer.setFactor(value.canvas, value.bounds)
  layer.setFactorOpacity(factorStrength.value)
  layer.setVisible(true)
  surfaceLayer?.setVisible(false)
  factorLayer.value = value
}
function setStrength(alpha: number) {
  hideThemes.value = false
  factorStrength.value = alpha
  if (factorLayer.value) imageryLayer?.setFactorOpacity(alpha)
}
function displayCorridor(value: LandscapeCorridor | null) {
  if (!value) {
    if (overlaySelection.value?.result === liveCorridor.value) overlaySelection.value = null
    if (sceneLandscapeSelection.value?.result === liveCorridor.value) sceneLandscapeSelection.value = null
    liveCorridor.value = null
    return
  }
  viewPanel.value?.reset()
  liveCorridor.value = value
  overlaySelection.value = { kind: 'corridor', result: value }
  overlayOpacity.value = 1
  overlayVisible.value = true
}
const mapKeys = computed(() => {
  const groups: MapKey[] = []
  if (gridAvailable.value && (hideThemes.value || !factorLayer.value || showCover.value && factorStrength.value < 1)) {
    if (showCover.value && cover.value && coverAlpha.value > 0) {
      groups.push({ title: imageryVisible.value ? '分类对照 ' + coverStrength.value + '%' : 'WorldCover 2021',
        kind: 'cover', items: cover.value.classes.map(c => ({ label: c.name, color: c.color, code: c.code })) })
    } else {
      groups.push({ title: imageryVisible.value ? '本地真彩' : 'DEM 地表',
        items: [{ label: 'DEM 边界', color: '#173d35' },
          ...(imageryVisible.value ? [{ label: '真彩不透明度 ' + Math.round(imageryOpacity.value * 100) + '%', color: '#527759' }]
            : [{ label: '地形明暗示意', color: '#8aa777' }]),
          ...(routeVisible.value && activeTrackId.value && colorMode.value !== 'slope' ? [{ label: '贴地路线', color: PRIMARY_ROUTE_COLOR }] : [])] })
    }
  }
  if (!hideThemes.value && surfaceVisible.value && factorLayer.value) {
    const { key } = factorLayer.value
    const read = localPanel.value?.readout
    groups.push({ ...key, note: (read ? '当前像元 ' + read + '　' : '单击地表读取数值。') + key.note })
  }
  if (!hideThemes.value && surfaceVisible.value && overlayVisible.value && overlayOpacity.value > 0 && overlayLegend.value.length) {
    const result = overlaySelection.value
    const note = result?.kind === 'corridor'
      ? '每侧 ' + result.result.landcover_statistics.buffer_m + ' m · 分段缓冲，非可视区或安全范围。' : ''
    groups.push({ title: result?.kind === 'viewshed' ? '地形视域' : '路线周边', items: overlayLegend.value, note })
  }
  if (routeVisible.value && activeTrackId.value && colorMode.value === 'slope' && selectedDatasetId.value) {
    groups.push({ title: 'GPS 沿线坡度', kind: 'line', items: slopeLegend })
  }
  if (sightLegend.value) groups.push(sightLegend.value)
  if (tinVisible.value) groups.push({ title: 'TIN', kind: 'line', items: [{ label: '三角网线框', color: '#f8e695' }] })
  if (activeTrackId.value && !selectedDatasetId.value && routeVisible.value) {
    groups.push({ title: '参考路线', kind: 'line', items: [{ label: '虚线 · 暂未贴地', color: REFERENCE_ROUTE_COLOR }] })
  }
  return groups
})

const artifacts = ref<LandscapeArtifact[]>([])
const artifactId = ref('')
const artifactBusy = ref(false)
const artifactMessage = ref('')
let artifactRequest: globalThis.AbortController | undefined
const viewMarkers: Entity[] = []
let overlayObserver: Entity | undefined
let overlayVersion = 0
const losPanel = ref<InstanceType<typeof SceneLineOfSight> | null>(null)
const losMode = ref<'A' | 'B' | null>(null)
const viewpointInfo = ref<ViewpointFeature['properties'] | null>(null)
const viewpointMessage = ref('')
const viewpointEntities = new Map<Entity, ViewpointFeature>()
const losPoints = new Map<Entity, [number, number, number]>()
let losResultLayer: ReturnType<typeof drawSightResult> | undefined
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
const reduceFlight = ref(reducedMotion.matches)
const flightPath = shallowRef<FlightPath>()
const flightPlaying = ref(false)
const flightActive = ref(false)
const flightSpeed = ref<FlightSpeed>(1)
const flightHeight = ref<FlightHeight>(DEFAULT_FLIGHT_HEIGHT)
let displayedFlightHeight: number = DEFAULT_FLIGHT_HEIGHT
let resizeFlightFrame = 0
const flightPerspective = ref<'follow' | 'first-person'>('follow')
const flightDistance = ref(0)
const flightProfileDistance = ref(0)
const flightMessage = ref('')
let flightRequest = 0
let flightTime: number | undefined
let flightNoticeTimer = 0
let lastFlightSegment: number | undefined
let lastFlightRun: number | undefined
let pointerStart: { x: number; y: number } | undefined
const elevationMessage = ref('点击三维场景查询已加载 DEM 的高程。')
const queryMethod = ref<'triangle' | 'bilinear' | 'nearest'>('triangle')
const queryLongitude = ref<string | number>('')
const queryLatitude = ref<string | number>('')
let matchVersion = 0
let surfaceVersion = 0
let queryVersion = 0
let viewer: Viewer | undefined
let tinLayer: ReturnType<typeof createTinLayer> | undefined
let surfaceLayer: ReturnType<typeof createDemSurfaceLayer> | undefined
let chunkLayers: Array<ReturnType<typeof createDemSurfaceLayer>> = []
let routeLayer: ReturnType<typeof createDrapedRouteLayer> | undefined
let routeModel: SceneRouteModel | undefined
let drapedTrack: DrapedTrack | undefined
let cursorPoint: Entity | undefined
let cursorLine: Entity | undefined
const cameraIntent = createSceneCameraIntent()
let queryHandler: { destroy(): unknown } | undefined
let imageryLayer: ReturnType<typeof createTexturedDemSurfaceLayer> | undefined
let ellipsoidImagery: ImageryLayer | undefined
const backdrop = computed(() => onlinePhase.value === 'online' && !surfaceVisible.value && !ellipsoidImagery
  ? '椭球参考面 · 无地形起伏' : showCover.value && surfaceVisible.value ? (imageryVisible.value ? '本地 DEM · 真彩与分类对照' : '本地 DEM · WorldCover 分类') : sceneBackdrop(
  !!selectedDatasetId.value && surfaceVisible.value, previewingSurface.value, surfaceLoading.value,
  !!imagery.value && imageryVisible.value && imageryOpacity.value > 0, !!ellipsoidImagery,
))
let loadedSurface: DemSurface | undefined
let loadedBounds: MapBounds | undefined
let disposed = false
let observer: globalThis.ResizeObserver | undefined

const overviewReady = ref(false)
const onlinePhase = ref<OnlinePhase>('offline')
const onlineMessage = ref('')
let overviewLayer: ImageryLayer | undefined
const meshStatus = ref('')
const network = ref(globalThis.navigator.onLine)
const onlineBusy = computed(() => onlinePhase.value === 'connecting' || onlinePhase.value === 'online')
const onlineBase = createOnlineBaseSession<UrlTemplateImageryProvider>((phase, message) => {
  onlinePhase.value = phase
  onlineMessage.value = message
}, provider => {
  const current = viewer
  if (!current || current.isDestroyed()) throw new Error('scene unavailable')
  const removeError = provider.errorEvent.addEventListener((event) => {
    event.retry = false
    onlineMessage.value = '部分在线瓦片不可用，缺片处使用低层级或本地背景。'
  })
  let layer: ImageryLayer
  try {
    const index = ellipsoidImagery ? current.imageryLayers.indexOf(ellipsoidImagery) : current.imageryLayers.length
    layer = current.imageryLayers.addImageryProvider(provider, index)
    current.scene.requestRender()
  } catch (error) { removeError(); throw error }
  return () => {
    removeError()
    if (current.isDestroyed()) return
    current.imageryLayers.remove(layer)
    current.scene.requestRender()
  }
})
function previewOnlineBase(accessToken: string) {
  if (!accessToken || onlineBusy.value || !viewerReady.value || !overviewLayer) return
  if (!globalThis.navigator.onLine) {
    onlineMessage.value = '浏览器当前离线。仍使用本地底图。'
    return
  }
  void onlineBase.start(async (live) => {
    const { UrlTemplateImageryProvider, Credit, WebMercatorTilingScheme } = await import('cesium')
    if (!live()) throw new Error('preview cancelled')
    return new UrlTemplateImageryProvider({
      url: tiandituTileTemplate(accessToken),
      tilingScheme: new WebMercatorTilingScheme(),
      minimumLevel: 1,
      maximumLevel: TDT_MAX_LEVEL,
      credit: new Credit(TDT_ATTRIBUTION, true),
      enablePickFeatures: false,
    })
  })
}
function closeOnlineBase() { onlineBase.offline() }
function onlineConnectionLost() { network.value = false }
function onlineConnectionRestored() { network.value = true }
watch([basemapKey, viewerReady, overviewReady, network], ([key, ready, overview, connected]) => {
  closeOnlineBase()
  if (key && ready && overview && connected) previewOnlineBase(key)
  else if (key && !connected) onlineMessage.value = '设备已断网，已回到本地。'
})
watch([onlinePhase, selectedDatasetId, surfaceVisible, basemapKey], ([phase, id, visible, key], _, cleanup) => {
  meshStatus.value = ''
  if (phase !== 'online' || !id || !visible || !key || !viewer || !loadedBounds) return
  if (!loadedSurface || !surfaceLayer) { meshStatus.value = '分块地形仅显示地球背景。'; return }
  const current = viewer, mesh = loadedSurface, extent = loadedBounds, base = surfaceLayer
  meshStatus.value = '正在准备可见地表纹理…'
  const stop = meshBasemap(current, extent, mesh.vertices, key, (canvas, b, partial) => {
    if (disposed || loadedSurface !== mesh) return
    if (!canvas) {
      imageryLayer?.setBasemap(null, extent)
      meshStatus.value = '在线纹理不可用，保留本地地表。'
      return
    }
    const layer = ensureTexturedSurface(current, mesh)
    layer.setBasemap(canvas, b)
    base.setVisible(false)
    layer.setVisible(surfaceVisible.value)
    meshStatus.value = partial ? '可见网格部分贴图，缺片处保留底色。' : '天地图已贴至可见 DEM 网格。'
  })
  cleanup(() => {
    stop()
    if (loadedSurface === mesh) imageryLayer?.setBasemap(null, extent)
  })
})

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
    current.scene.canvas.tabIndex = 0
    const controller = current.scene.screenSpaceCameraController
    controller.enableRotate = true; controller.enableTilt = true; controller.enableZoom = true; controller.enableTranslate = true
    controller.rotateEventTypes = C.CameraEventType.LEFT_DRAG
    controller.tiltEventTypes = [C.CameraEventType.RIGHT_DRAG, C.CameraEventType.MIDDLE_DRAG, C.CameraEventType.PINCH]
    controller.zoomEventTypes = [C.CameraEventType.WHEEL, C.CameraEventType.PINCH]
    frameView(current, 0, true)
    current.scene.renderError.addEventListener(() => {
      error.value = '三维渲染失败，请检查浏览器硬件加速后重新进入本模块。二维路线分析仍可使用。'
      viewerReady.value = false
      current.useDefaultRenderLoop = false
    })
    const handler = new C.ScreenSpaceEventHandler(current.scene.canvas)
    handler.setInputAction((event: { position: import('cesium').Cartesian2 }) => {
      if (current.isDestroyed()) return
      const datasetId = selectedDatasetId.value
      const pickedEntity = current.scene.pick(event.position)?.id
      const overCursor = !!pickedEntity && (pickedEntity === cursorPoint || pickedEntity === cursorLine)
      const target = overCursor
        ? current.scene.drillPick(event.position, 6).map(hit => routeLayer?.targetFor(hit.id)).find(Boolean)
        : routeLayer?.targetFor(pickedEntity)
      const viewpoint = viewpointEntities.get(pickedEntity)
      const endpoint = losPoints.get(pickedEntity)
      if (pickingView.value) {
        const onRoute = target && pickedRoutePosition(current.scene, event.position, target)
        viewPanel.value?.pick(onRoute || groundPosition())
        return
      }
      const action = sceneClickAction(target, !!datasetId, !!losMode.value)
      if (action === 'line-of-sight') {
        const known = viewpoint?.geometry.coordinates ?? endpoint
        const routePoint = target && pickedRoutePosition(current.scene, event.position, target)
        if (known) void losPanel.value?.pick(known[0], known[1])
        else if (routePoint) void losPanel.value?.pick(routePoint.lon, routePoint.lat)
        else {
          const position = groundPosition()
          void losPanel.value?.pick(position?.lon, position?.lat)
        }
        return
      }
      if (viewpoint || endpoint) {
        viewpointInfo.value = viewpoint?.properties ?? { name: pickedEntity.name, category: '通视端点', note: '' }
        return
      }
      if (action === 'route' && target && routeModel) {
        const point = pickedProfile(current.scene, event.position, target, routeModel)
        profilePanel.value?.open()
        if (point) {
          if (target.kind === 'feature') cameraIntent.recordUserView()
          selectProfile(point, false, target.kind === 'feature' ? target.label : '')
        }
        else {
          activeFeatureLabel.value = ''
          selectedProfile.value = null
          drawProfileCursor()
          profilePositionNote.value = '该位置没有可匹配的剖面样点。'
        }
        return
      }
      if (action !== 'elevation' || !datasetId) return
      const position = groundPosition()
      if (!position) { elevationMessage.value = '此处无法定位，请点击地球表面后重试。'; return }
      queryAt(datasetId, position.lon, position.lat)

      function groundPosition() {
        const isAnalysisGraphic = overCursor || losResultLayer?.entities.includes(pickedEntity) || (!!overlayObserver && pickedEntity === overlayObserver)
        const picked = !isAnalysisGraphic && current.scene.pickPositionSupported ? current.scene.pickPosition(event.position) : undefined
        const ray = current.camera.getPickRay(event.position)
        const point = picked || (ray ? current.scene.globe.pick(ray, current.scene) : undefined)
        const position = point && C.Cartographic.fromCartesian(point)
        return position && { lon: C.Math.toDegrees(position.longitude), lat: C.Math.toDegrees(position.latitude) }
      }
    }, C.ScreenSpaceEventType.LEFT_CLICK)
    queryHandler = handler
    observer = new globalThis.ResizeObserver(() => { if (!current.isDestroyed()) { current.resize(); current.scene.requestRender() } })
    observer.observe(host.value)
    viewerReady.value = true
    const provider = await C.TileMapServiceImageryProvider.fromUrl(C.buildModuleUrl('Assets/Textures/NaturalEarthII/'), {
      maximumLevel: 2, credit: 'Natural Earth II · public domain',
    })
    if (!disposed && !current.isDestroyed()) {
      overviewLayer = current.imageryLayers.addImageryProvider(provider, 0)
      overviewReady.value = true
      current.scene.requestRender()
    }
  } catch {
    if (!disposed) error.value = '三维背景初始化失败。请检查 WebGL 与本地 Cesium 资源；可继续使用二维路线分析。'
  }
}
async function loadImagery(id = '', restore = false, prepareOnly = false) {
  if (!viewer || viewer.isDestroyed() || imageryLoading.value) return
  if (!id && !loadedSurface) { imageryMessage.value = '请先加载与既有本机影像相交的 DEM 地表。'; return }
  if (chunkLayers.length) { imageryMessage.value = '当前分块 DEM 暂不支持真彩色贴图。'; return }
  const current = viewer
  const trackId = imageryKey.value
  const request = ++imageryRequest
  imageryLoading.value = true
  imageryMessage.value = '正在核验本地影像…'
  const version = surfaceVersion
  const preference = restore && trackId ? sceneSelections.get(trackId) : undefined
  try {
    let info: LocalImageryStatus
    if (id) {
      const item = products.value.find(product => product.id === id)
      if (!item) throw new Error('所选影像不在当前目录。')
      if (!imageryIsReady(item)) throw new Error(imageryAvailabilityLabels[item.availability])
      info = { available: true, bounds: item.bounds, image_url: item.image_url,
        scene_id: id, acquired_on: item.acquired.slice(0, 10), crs: item.crs, attribution: item.attribution }
      if (item.kind === 'local_geotiff') {
        Object.assign(info, { source: item.local_source.source, license: item.local_source.license,
          archived_on: item.local_source.archived_on })
      } else {
        Object.assign(info, { source: 'Copernicus Data Space Ecosystem', resolution_m: item.nominal_resolution_m,
          downloaded_on: item.sources.map(source => source.downloaded.slice(0, 10)).sort().at(-1),
          license: 'Copernicus Sentinel 数据许可' })
      }
    } else info = await getLocalImagery()
    if (!info.available || !info.bounds || !info.image_url) throw new Error(info.message || '本地影像不可用')
    if (disposed || version !== surfaceVersion || current.isDestroyed()) return
    const opacity = preference?.opacity ?? imageryOpacity.value
    const visible = prepareOnly ? imageryVisible.value : preference?.visible ?? true
    const url = localImageryUrl(info.image_url)
    const b = info.bounds
    const overlaps = loadedBounds && boundsOverlap(loadedBounds, b)
    if (loadedSurface && surfaceLayer && overlaps) {
      const grid = await alignImagery(selectedDatasetId.value!, id)
      if (disposed || version !== surfaceVersion || current.isDestroyed()) return
      checkLayer(grid, selectedDatasetId.value!, selectedSourceHash.value, coverGrid.value)
      const layer = ensureTexturedSurface(current, loadedSurface)
      const success = await layer.replace(localImageryUrl(grid.image_url), grid.display_bounds, grid)
      if (!success || disposed || version !== surfaceVersion || !surfaceLayer) return
      layer.setOpacity(opacity); layer.setVisible(surfaceVisible.value); layer.setImageryVisible(visible)
      rgbGrid.value = grid
      await measureIntersection()
      if (disposed || version !== surfaceVersion || current.isDestroyed()) return
      if (ellipsoidImagery) { current.imageryLayers.remove(ellipsoidImagery); ellipsoidImagery = undefined }
      surfaceLayer.setVisible(false)
      imageryMessage.value = `与 DEM 同网格 ${grid.width}×${grid.height}，覆盖有效地表 ${grid.coverage_pct.toFixed(1)}%。未覆盖处显示底图或地表底色。`
    } else {
      if (loadedSurface) throw new Error('源影像未覆盖当前 DEM，保留原地表。')
      const C = await import('cesium')
      const rectangle = C.Rectangle.fromDegrees(b.west, b.south, b.east, b.north)
      const provider = await C.SingleTileImageryProvider.fromUrl(url, { rectangle, credit: info.attribution })
      if (disposed || version !== surfaceVersion || current.isDestroyed()) return
      const next = current.imageryLayers.addImageryProvider(provider)
      next.show = visible; next.alpha = opacity
      if (ellipsoidImagery) current.imageryLayers.remove(ellipsoidImagery)
      ellipsoidImagery = next
      imageryLayer?.clearImagery()
      if (!restore || !activeTrackId.value) current.camera.flyTo({ destination: rectangle, duration: cameraDuration(.6) })
      current.scene.requestRender()
      imageryMessage.value = '当前没有已加载的 DEM，影像按地理范围叠加在椭球上。'
    }
    activeImageryId = id
    imagery.value = info; imageryVisible.value = visible; imageryOpacity.value = opacity
    if (trackId) sceneSelections.set(trackId, { id, visible, opacity })
  } catch (cause) { if (!disposed && version === surfaceVersion) imageryMessage.value = (cause instanceof Error ? cause.message : '影像加载失败。') + ' 请核对本机影像和当前地形后重试。' }
  finally { if (!disposed && imageryRequest === request) imageryLoading.value = false }
}

function ensureTexturedSurface(current: Viewer, surface: DemSurface) {
  return imageryLayer ??= createTexturedDemSurfaceLayer(current, surface)
}

function removeOverlayObserver() {
  for (const marker of viewMarkers.splice(0)) if (viewer && !viewer.isDestroyed()) viewer.entities.remove(marker)
  if (overlayObserver && viewer && !viewer.isDestroyed()) viewer.entities.remove(overlayObserver)
  overlayObserver = undefined
}

function clearSightGraphics() {
  sightLegend.value = null
  losResultLayer?.dispose()
  losResultLayer = undefined
  if (viewer && !viewer.isDestroyed()) {
    for (const entity of losPoints.keys()) viewer.entities.remove(entity)
    viewer.scene.requestRender()
  }
  losPoints.clear()
}

function previewSight(points: [number, number, number][]) {
  clearSightGraphics()
  if (!viewer || viewer.isDestroyed()) return
  points.forEach(([lon, lat, height], index) => {
    const marker = viewer!.entities.add({
      name: index === 0 ? '通视起点 A' : '通视目标 B', position: Cartesian3.fromDegrees(lon, lat, height),
      point: { pixelSize: 13, color: index === 0 ? Color.CYAN : Color.ORANGE, outlineColor: Color.BLACK, outlineWidth: 2, disableDepthTestDistance: Infinity },
    })
    losPoints.set(marker, [lon, lat, height])
  })
  viewer.scene.requestRender()
}

function showSight(result: LineOfSightResult) {
  if (!viewer || viewer.isDestroyed()) return
  const first = result.samples[0], last = result.samples.at(-1)
  if (!first || !last) return
  previewSight([[first.lon, first.lat, first.sight_m], [last.lon, last.lat, last.sight_m]])
  losResultLayer = drawSightResult(viewer, result)
  sightLegend.value = { title: '两点通视', kind: 'line',
    items: [{ label: '起点 A', color: '#00ffff' }, { label: '目标 B', color: '#ffa500' },
      ...sightSections(result).map(s => sightKeys[s.kind])] }
}

async function loadSceneViewpoints(dataset: string, hash: string, bounds: MapBounds, version: number) {
  viewpointMessage.value = ''
  try {
    const result = await getViewpoints()
    const candidates = result.features.filter(feature => {
      const [lon, lat] = feature.geometry.coordinates
      return feature.geometry.type === 'Point' && lon >= bounds.west && lon <= bounds.east && lat >= bounds.south && lat <= bounds.north
    })
    for (let i = 0; i < candidates.length; i += 6) {
      if (disposed || version !== surfaceVersion) return
      const batch = await Promise.allSettled(candidates.slice(i, i + 6).map(async feature => {
        const [lon, lat] = feature.geometry.coordinates
        return { feature, lon, lat, sample: await queryTerrainElevation(dataset, lon, lat) }
      }))
      const current = viewer
      if (disposed || version !== surfaceVersion || !current || current.isDestroyed()) return
      for (const item of batch) {
        if (item.status !== 'fulfilled') continue
        const { feature, lon, lat, sample } = item.value
        if (!sample.valid || sample.elevation_m === null || sample.sha256 !== hash) continue
        const marker = current.entities.add({
          name: feature.properties.name, position: Cartesian3.fromDegrees(lon, lat, sample.elevation_m),
          point: { pixelSize: 10, color: Color.AQUAMARINE, outlineColor: Color.BLACK, outlineWidth: 2, disableDepthTestDistance: Infinity },
        })
        viewpointEntities.set(marker, feature)
      }
      current.scene.requestRender()
    }
    if (candidates.length > viewpointEntities.size) viewpointMessage.value = '部分观景点没有可核验的 DEM 高程。'
  } catch { if (!disposed && version === surfaceVersion) viewpointMessage.value = '本地观景点暂不可读，仍可点选场景地表。' }
}

function applyOverlayVisibility() {
  if (factorLayer.value) imageryLayer?.setFactorOpacity(hideThemes.value ? 0 : factorStrength.value)
  const active = overlayVisible.value && !hideThemes.value
  imageryLayer?.setOverlayOpacity(active ? overlayOpacity.value : 0)
  for (const marker of viewMarkers) marker.show = active && surfaceVisible.value
  if (overlayObserver) overlayObserver.show = active && surfaceVisible.value
  if (viewer && !viewer.isDestroyed()) viewer.scene.requestRender()
}

function syncSurfaceVisibility() {
  if (imageryLayer?.installed) imageryLayer.setVisible(surfaceVisible.value)
  else if (chunkLayers.length) chunkLayers.forEach(layer => layer.setVisible(surfaceVisible.value))
  else surfaceLayer?.setVisible(surfaceVisible.value)
}

async function refreshOverlay() {
  const version = ++overlayVersion
  removeOverlayObserver()
  imageryLayer?.clearOverlay()
  overlayLegend.value = []
  overlayNote.value = ''
  const selection = overlaySelection.value
  const dataset = selectedDatasetId.value
  const hash = selectedSourceHash.value
  const current = viewer
  overlayMessage.value = selection ? '加载与成果匹配的本地 DEM 后即可查看。' : '从景观分析打开结果，或选择已保存成果。'
  if (!selection || !current || current.isDestroyed() || !dataset || !hash) return
  const issue = landscapeOverlayIssue(selection, dataset, hash, activeTrackId.value, !!chunkLayers.length)
  if (issue) { overlayMessage.value = issue; return }
  if (!loadedSurface || !loadedBounds || !surfaceLayer) return
  try {
    const texture = sceneLandscapeTexture(selection, loadedBounds)
    const layer = ensureTexturedSurface(current, loadedSurface)
    hideThemes.value = false
    layer.setOverlay(texture.canvas, texture.bounds)
    layer.setVisible(surfaceVisible.value)
    surfaceLayer.setVisible(false)
    overlayLegend.value = texture.legend
    overlayNote.value = texture.note
    overlayMessage.value = selection.kind === 'viewshed' ? '视域已叠加到当前 DEM。' : '路线周边统计轮廓已叠加到当前 DEM。'
    applyOverlayVisibility()
    if (selection.kind !== 'viewshed') return
    if (selection.result.observers) {
      const view = selection.result
      for (const [index,[row,col,height]] of selection.result.observers.entries()) {
        const p=viewshedObserver({...view,observer_cell:[row,col]})
        viewMarkers.push(current.entities.add({
          name: '观察点 '+ 'ABCDE'[index],
          position:Cartesian3.fromDegrees(p.lon,p.lat,height+view.parameters.observer_height_m),
          point:{pixelSize:9,color:Color.YELLOW,outlineColor:Color.BLACK,outlineWidth:2,disableDepthTestDistance:Infinity},
          label:{text:'ABCDE'[index],font:'bold 15px sans-serif',showBackground:true,
            pixelOffset:new Cartesian2(0,-18),disableDepthTestDistance:Infinity},
        }))
      }
      overlayMessage.value='频次已叠加，0 表示所有点都不可见。'
      applyOverlayVisibility()
      return
    }
    const observer = viewshedObserver(selection.result)
    const offset = selection.result.parameters.observer_height_m
    const sample = await queryTerrainElevation(dataset, observer.lon, observer.lat, 'nearest')
    if (disposed || version !== overlayVersion || current.isDestroyed()) return
    if (!sample.valid || sample.elevation_m === null || sample.sha256 !== hash || !Number.isFinite(offset)) {
      overlayMessage.value = '视域已叠加，观察点高程无法核验。'
      return
    }
    overlayObserver = current.entities.add({ name: '视域观察点',
      position: Cartesian3.fromDegrees(observer.lon, observer.lat, sample.elevation_m + offset),
      point: { pixelSize: 10, color: Color.YELLOW, outlineColor: Color.BLACK, outlineWidth: 2, disableDepthTestDistance: Infinity },
    })
    applyOverlayVisibility()
  } catch (cause) {
    if (!disposed && version === overlayVersion) overlayMessage.value = overlayLegend.value.length
      ? '视域已叠加，观察点高程无法读取。'
      : cause instanceof Error ? cause.message : '暂时无法叠加此景观成果。'
  }
}

async function listSceneArtifacts() {
  artifactBusy.value = true; artifactMessage.value = '正在读取本地成果目录…'
  try {
    const response = await getLandscapeArtifacts()
    if (disposed) return
    artifacts.value = response.artifacts.filter(item => ['viewshed', 'corridor'].includes(item.kind))
    artifactMessage.value = artifacts.value.length ? '' : '没有已保存的视域或路线周边统计成果。'
  } catch {
    if (!disposed) artifactMessage.value = '无法读取本地成果目录。'
  } finally { if (!disposed) artifactBusy.value = false }
}

async function chooseSceneArtifact() {
  if (!artifactId.value) return
  artifactRequest?.abort()
  const request = new globalThis.AbortController()
  artifactRequest = request
  artifactBusy.value = true; artifactMessage.value = '正在核验已保存成果…'
  try {
    const result = await getSceneLandscapeArtifact(artifactId.value, request.signal)
    if (disposed || request.signal.aborted) return
    viewPanel.value?.reset()
    overlaySelection.value = result
    overlayVisible.value = true
    artifactMessage.value = ''
    if (!activeTrackId.value && result.kind === 'viewshed' && selectedDatasetId.value !== result.result.dataset_id) {
      await loadSurface(result.result.dataset_id, true)
    }
  } catch (cause) {
    if (!disposed && !request.signal.aborted) artifactMessage.value = cause instanceof Error ? cause.message : '无法读取此成果。'
  } finally { if (!disposed && !request.signal.aborted) artifactBusy.value = false }
}
watch([overlaySelection, selectedDatasetId, selectedSourceHash], refreshOverlay, { immediate: true })
watch([overlayVisible, overlayOpacity, surfaceVisible, hideThemes], applyOverlayVisibility)
watch(hasThemes, value => { if (!value) hideThemes.value = false })
watch([overlayVisible, overlaySelection], ([visible, selection]) => {
  const entry = sharedAnalysis.find(activeTrackId.value)
  if (entry?.corridor && liveCorridor.value) entry.showCorridor = visible && selection?.result === liveCorridor.value
})
watch([imageryVisible, imageryOpacity], ([visible, opacity]) => {
  imageryLayer?.setImageryVisible(visible)
  imageryLayer?.setOpacity(opacity)
  if (ellipsoidImagery && viewer && !viewer.isDestroyed()) {
    ellipsoidImagery.show = visible; ellipsoidImagery.alpha = opacity; viewer.scene.requestRender()
  }
  if (activeImageryId !== undefined) {
    sceneSelections.set(imageryKey.value, { id: activeImageryId, visible, opacity })
  }
})
watch(imageryKey, trackId => {
  const version = ++libraryRequest
  products.value = []
  imageryCatalogError.value = ''
  productId.value = sceneSelections.get(trackId)?.id ?? ''
  libraryReady = fetchRouteImagery(trackId, version)
}, { immediate: true })
async function fetchRouteImagery(trackId: string, version: number) {
  try {
    const library = await getCatalogImagery()
    if (!disposed && libraryRequest === version) {
      products.value = library.products.filter(item => imageryMatchesRoute(item, trackId, currentTrack.route.value?.bounds))
      if (productId.value && !selectedImagery.value) productId.value = ''
      if (!productId.value && !sceneSelections.has(trackId) && currentTrack.route.value) {
        productId.value = recommendImagery(products.value, currentTrack.route.value.segments)?.item.id ?? ''
      }
    }
  } catch (cause) {
    if (!disposed && version === libraryRequest) {
      productId.value = ''
      imageryCatalogError.value = cause instanceof Error ? cause.message : '无法读取影像空间目录。'
    }
  }
}

async function restoreImagery() {
  const trackId = imageryKey.value
  const version = surfaceVersion
  await libraryReady
  if (disposed || surfaceVersion !== version || imageryKey.value !== trackId) return
  const preference = trackId ? sceneSelections.get(trackId) : undefined
  if (!preference) return
  if (!preference.id && !loadedSurface) return
  if (preference.id && !products.value.some(item => item.id === preference.id)) return
  productId.value = preference.id
  await loadImagery(preference.id, true)
}
function queryAt(datasetId: string, lon: number, lat: number) {
  if (!Number.isFinite(lon) || !Number.isFinite(lat) || Math.abs(lon) > 180 || Math.abs(lat) > 90) {
    queryVersion++; elevationMessage.value = '请输入有效经纬度：经度 −180 至 180，纬度 −90 至 90。'; return
  }
  localPanel.value?.probe(lon, lat)
  const version = ++queryVersion
  elevationMessage.value = '正在查询本地 DEM 高程…'
  void queryTerrainElevation(datasetId, lon, lat, queryMethod.value).then(result => {
    if (disposed || version !== queryVersion || selectedDatasetId.value !== datasetId) return
    elevationMessage.value = result.valid && result.elevation_m !== null
      ? `${result.longitude.toFixed(6)}°, ${result.latitude.toFixed(6)}°：${result.elevation_m.toFixed(2)} m；${result.source}；${result.horizontal_crs}；${result.vertical_datum}；${result.sampling_method}。`
      : `该位置无有效高程：${result.reason || '范围外或无效像元'}。`
  }).catch(cause => { if (!disposed && version === queryVersion) elevationMessage.value = cause instanceof Error ? cause.message : '高程查询失败。' })
}
function queryEnteredPosition() {
  const datasetId = selectedDatasetId.value
  if (!datasetId) return
  const position = parseQueryCoordinates(queryLongitude.value, queryLatitude.value)
  if (!position) { queryVersion++; elevationMessage.value = '请输入有效经纬度：经度 −180 至 180，纬度 −90 至 90。'; return }
  queryAt(datasetId, position[0], position[1])
}
function cameraDuration(seconds: number) {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : seconds
}

function frameView(current: Viewer, duration: number, preferRoute = false) {
  const route = currentTrack.route.value
  const bounds = preferRoute ? route?.bounds ?? loadedBounds : loadedBounds ?? route?.bounds
  if (!bounds) {
    current.camera.flyTo({ destination: Cartesian3.fromDegrees(105, 30, 22000000), duration })
    return
  }
  const targetHeight = preferRoute && route && bounds === route.bounds ? drapedViewHeight(drapedTrack) : 0
  const tight = route && bounds === route.bounds && bounds.east - bounds.west > 180
    ? BoundingSphere.fromPoints(route.segments.flatMap(segment => segment.coordinates.map(([lon, lat]) => Cartesian3.fromDegrees(lon, lat, targetHeight))))
    : BoundingSphere.fromRectangle3D(Rectangle.fromDegrees(bounds.west, bounds.south, bounds.east, bounds.north), undefined, targetHeight)
  const radius = Math.max(tight.radius, 500)
  current.camera.flyToBoundingSphere(new BoundingSphere(tight.center, radius), {
    offset: new HeadingPitchRange(0, CesiumMath.toRadians(-42), Math.max(radius * 2.7, 1350)), duration,
  })
  current.scene.requestRender()
}

function resetView() {
  if (!viewer || viewer.isDestroyed()) return
  pauseFlight()
  if (loadedSurface && loadedBounds && surfaceVisible.value) { fitGrid(); return }
  frameView(viewer, cameraDuration(.8))
}

function frameRouteAutomatically(duration = cameraDuration(.8)) {
  if (!viewer || viewer.isDestroyed() || !cameraIntent.allowsAutomaticFit()) return
  frameView(viewer, duration, true)
}

function drawProfileCursor(fly = false) {
  const current = viewer
  const point = selectedProfile.value
  const coordinate = point && routeModel?.matchProfile(point)?.coordinate
  profilePositionNote.value = point
    ? routeModel?.reference ? '未贴地 · 椭球参考位置' : coordinate ? `最近贴地点 DEM 高程 ${coordinate[2].toFixed(1)} m` : '此处无 DEM 高程，无法显示贴地游标。'
    : ''
  if (!current || current.isDestroyed()) return
  if (!point || !coordinate) {
    if (cursorPoint) cursorPoint.show = false
    if (cursorLine) cursorLine.show = false
    current.scene.requestRender()
    return
  }
  const [lon, lat, height] = coordinate
  const base = Cartesian3.fromDegrees(lon, lat, height)
  const leadLength = Math.max(30, Math.min(130, Cartesian3.distance(current.camera.positionWC, base) * .023))
  const top = Cartesian3.fromDegrees(lon, lat, height + leadLength)
  cursorPoint ??= current.entities.add({ point: {
    pixelSize: 12, color: Color.fromCssColorString('#fff4bd'), outlineColor: Color.fromCssColorString('#243a31'),
    outlineWidth: 2, disableDepthTestDistance: Number.POSITIVE_INFINITY,
  } })
  cursorLine ??= current.entities.add({ polyline: {
    width: 2, material: Color.fromCssColorString('#fff4bd'), arcType: ArcType.NONE,
  } })
  if (cursorPoint.position instanceof ConstantPositionProperty) cursorPoint.position.setValue(base)
  else cursorPoint.position = new ConstantPositionProperty(base)
  if (cursorLine.polyline?.positions instanceof ConstantProperty) cursorLine.polyline.positions.setValue([base, top])
  else if (cursorLine.polyline) cursorLine.polyline.positions = new ConstantProperty([base, top])
  cursorPoint.show = cursorLine.show = showSceneProfileCursor(flightActive.value, flightPerspective.value)
  current.scene.requestRender()
  if (fly) {
    const { heading, pitch } = current.camera
    current.camera.flyToBoundingSphere(new BoundingSphere(base, 30), {
      offset: new HeadingPitchRange(heading, pitch, 420), duration: cameraDuration(.65),
    })
  }
}

function selectProfile(point: ProfilePoint, fly = false, featureLabel = '') {
  selectedProfile.value = point
  activeFeatureLabel.value = featureLabel
  drawProfileCursor(fly)
}

function pauseFlight() {
  if (!flightPlaying.value) return
  flightPlaying.value = false
  window.cancelAnimationFrame(flightRequest)
  flightRequest = 0
  flightTime = undefined
  flightMessage.value = '飞行已暂停。'
}

function stopFlight() {
  window.cancelAnimationFrame(resizeFlightFrame)
  resizeFlightFrame = 0
  displayedFlightHeight = flightHeight.value
  pauseFlight()
  window.clearTimeout(flightNoticeTimer)
  flightActive.value = false
  flightDistance.value = 0
  flightProfileDistance.value = 0
  lastFlightRun = lastFlightSegment = undefined
  flightMessage.value = ''
}

function applyFlightPosition(metres: number) {
  const path = flightPath.value, current = viewer
  if (!path || !current || current.isDestroyed()) return
  flightDistance.value = Math.max(0, Math.min(path.total, metres))
  const frame = flightFrame(path, flightDistance.value)
  if (lastFlightRun !== undefined && lastFlightRun !== frame.runIndex) {
    flightMessage.value = lastFlightSegment === frame.segmentIndex
      ? `已跳过第 ${frame.segmentIndex + 1} 段内的 NoData 断点。`
      : `已跳过第 ${lastFlightSegment! + 1} 段与第 ${frame.segmentIndex + 1} 段之间的断点。`
    window.clearTimeout(flightNoticeTimer)
    const notice = flightMessage.value
    flightNoticeTimer = window.setTimeout(() => { if (flightMessage.value === notice) flightMessage.value = '' }, 3200)
  }
  lastFlightRun = frame.runIndex; lastFlightSegment = frame.segmentIndex
  flightProfileDistance.value = frame.profileDistance
  const location = Cartographic.fromCartesian(frame.position)
  if (flightPerspective.value === 'follow') {
    current.camera.lookAtTransform(Matrix4.IDENTITY)
    current.camera.setView(followFlightCamera(path, flightDistance.value, displayedFlightHeight))
  } else {
    current.camera.setView({
      destination: Cartesian3.fromRadians(location.longitude, location.latitude, location.height + 1.7),
      orientation: { heading: frame.heading, pitch: -.05, roll: 0 },
    })
  }
  const point = routeModel?.profileFromRun(frame.runIndex, CesiumMath.toDegrees(location.longitude), CesiumMath.toDegrees(location.latitude), {
    edgeIndex: frame.edgeIndex, fraction: frame.fraction,
  })
  if (point && point !== selectedProfile.value) selectProfile(point)
  current.scene.requestRender()
}

function stepFlight(now: number) {
  const path = flightPath.value
  if (!path || !flightPlaying.value || disposed) return
  const elapsed = flightTime === undefined ? 0 : (now - flightTime) / 1000
  flightTime = now
  displayedFlightHeight = easeFlightHeight(displayedFlightHeight, flightHeight.value, elapsed)
  applyFlightPosition(advanceFlightDistance(flightDistance.value, elapsed, flightSpeed.value))
  if (flightDistance.value < path.total) flightRequest = window.requestAnimationFrame(stepFlight)
  else {
    pauseFlight()
    flightMessage.value = '已到达贴地路线终点。'
  }
}

function toggleFlight() {
  if (flightPlaying.value) { pauseFlight(); return }
  const path = flightPath.value
  if (!path || reduceFlight.value || losMode.value || !viewer || viewer.isDestroyed()) return
  if (flightDistance.value >= path.total) stopFlight()
  viewer.camera.cancelFlight()
  flightActive.value = flightPlaying.value = true
  flightTime = undefined
  flightMessage.value = ''
  flightRequest = window.requestAnimationFrame(stepFlight)
}

function seekFlight(metres: number) {
  if (!Number.isFinite(metres) || !flightPath.value || !viewer || viewer.isDestroyed()) return
  pauseFlight()
  viewer.camera.cancelFlight()
  flightActive.value = true
  flightMessage.value = ''
  applyFlightPosition(metres)
}

function jumpFlight(mode: 'run' | 'kilometre') {
  const path = flightPath.value
  if (!path) return
  if (!flightActive.value) { seekFlight(0); return }
  const next = mode === 'run' ? path.runs.find(run => run.start > flightDistance.value)?.start ?? path.total : flightDistance.value + 1000
  seekFlight(next)
}

function selectFromChart(point: ProfilePoint) {
  cameraIntent.recordUserView()
  const path = flightPath.value
  const match = flightActive.value && path && routeModel?.matchProfile(point)
  const distance = match && path ? flightDistanceForVertex(path, match.runIndex, match.vertexIndex) : undefined
  if (distance !== undefined) { seekFlight(distance); return }
  if (flightActive.value) pauseFlight()
  selectProfile(point, true)
}

function scenePointerDown(event: globalThis.PointerEvent) {
  if (viewer && !viewer.isDestroyed()) viewer.scene.canvas.focus({ preventScroll: true })
  if (event.pointerType === 'touch' && !event.isPrimary) pauseFlight()
  pointerStart = { x: event.clientX, y: event.clientY }
}

function scenePointerMove(event: globalThis.PointerEvent) {
  if (!event.buttons) { pointerStart = undefined; return }
  if (pointerStart && Math.hypot(event.clientX - pointerStart.x, event.clientY - pointerStart.y) > 4) {
    keepUserCameraView()
  }
}

function keepUserCameraView() {
  cameraIntent.recordUserView()
  if (viewer && !viewer.isDestroyed()) viewer.camera.cancelFlight()
  pauseFlight()
}

function sceneKey(event: globalThis.KeyboardEvent) {
  if (event.key === 'Escape') {
    if (!viewPanel.value?.cancel() && !losPanel.value?.cancel()) {
      if (!flightActive.value) return
      stopFlight()
    }
    event.preventDefault()
    event.stopImmediatePropagation()
  } else if (event.code === 'Space' && host.value?.contains(document.activeElement) && flightPath.value && !reduceFlight.value) {
    event.preventDefault()
    if (!event.repeat) toggleFlight()
  }
}

function updateReducedMotion(event: globalThis.MediaQueryListEvent) {
  reduceFlight.value = event.matches
  if (event.matches) pauseFlight()
}

function pauseBackgroundFlight() {
  if (document.hidden) pauseFlight()
}

watch(flightPerspective, () => { if (flightActive.value) applyFlightPosition(flightDistance.value) })
watch(flightHeight, () => {
  window.cancelAnimationFrame(resizeFlightFrame)
  resizeFlightFrame = 0
  if (!flightActive.value || reduceFlight.value || flightPerspective.value !== 'follow') {
    displayedFlightHeight = flightHeight.value
    if (flightActive.value && flightPerspective.value === 'follow') applyFlightPosition(flightDistance.value)
    return
  }
  if (flightPlaying.value) return
  let last = globalThis.performance.now()
  function move(now: number) {
    resizeFlightFrame = 0
    if (!flightActive.value || flightPlaying.value || disposed || flightPerspective.value !== 'follow') return
    displayedFlightHeight = easeFlightHeight(displayedFlightHeight, flightHeight.value, (now - last) / 1000)
    last = now
    applyFlightPosition(flightDistance.value)
    if (displayedFlightHeight !== flightHeight.value) resizeFlightFrame = window.requestAnimationFrame(move)
  }
  resizeFlightFrame = window.requestAnimationFrame(move)
})
watch([flightActive, flightPerspective], () => drawProfileCursor())

function routeFeatures(model: SceneRouteModel) {
  const features: SceneRouteFeature[] = []
  const missing: string[] = []
  const analysis = currentTrack.route.value?.analysis
  if (!analysis || model.reference) return { features, missing }
  const entries = [
    ['最高点', analysis.highest_point, false],
    ['最低点', analysis.lowest_point, false],
    ['最大上坡点', analysis.slope_summary.max_uphill_point, true],
    ['最大下坡点', analysis.slope_summary.max_downhill_point, true],
  ] as const
  for (const [label, point, labelBelow] of entries) {
    if (!point) continue
    const match = model.matchProfile(point)
    if (!match) {
      missing.push(label)
      continue
    }
    const existing = features.find(item => item.point.segment_index === point.segment_index && item.point.distance_m === point.distance_m)
    if (existing) existing.label += ` / ${label}`
    else features.push({ point, coordinate: match.coordinate, label, labelBelow })
  }
  return { features, missing }
}

function showRoute(model: SceneRouteModel, drape?: DrapedTrack) {
  const current = viewer
  if (!current || current.isDestroyed()) return
  const sections = model.runs.flatMap(run => !model.reference && colorMode.value === 'slope'
    ? buildSlopeSections(run).map(section => ({ ...section, runIndex: run.runIndex }))
    : [{ runIndex: run.runIndex, firstVertexIndex: 0, coordinates: run.coordinates }])
  const firstRun = model.runs[0], lastRun = model.runs.at(-1)
  const { features, missing } = routeFeatures(model)
  const nextLayer = createDrapedRouteLayer(current, {
    segments: model.runs.map(run => ({ segment_index: run.segmentIndex, coordinates: run.coordinates })),
    start: drape ? drape.start : firstRun?.coordinates[0] ?? null,
    end: drape ? drape.end : lastRun?.coordinates.at(-1) ?? null,
  }, { reference: model.reference, sections, features })
  nextLayer.setRouteVisible(routeVisible.value)
  nextLayer.setStartVisible(startVisible.value)
  nextLayer.setEndVisible(endVisible.value)
  nextLayer.setFeaturesVisible(featuresVisible.value)
  routeLayer?.dispose()
  routeLayer = nextLayer
  routeModel = model
  drapedTrack = drape
  missingFeatureHeights.value = missing
  drawProfileCursor()
}

function showReferenceRoute() {
  const route = currentTrack.route.value
  if (route && !routeModel?.reference) showRoute(createSceneRouteModel(route))
}
async function focusRoutePoint(kind: 'highest' | 'lowest' | 'selected') {
  pauseFlight()
  const current = viewer
  const dataset = selectedDatasetId.value
  const route = currentTrack.route.value
  const point = kind === 'highest' ? route?.analysis.highest_point : route?.analysis.lowest_point
  const position = kind === 'selected'
    ? parseQueryCoordinates(queryLongitude.value, queryLatitude.value)
    : point ? [point.lon, point.lat] : null
  if (!current || current.isDestroyed() || !dataset || !position) {
    elevationMessage.value = '请先加载地形，并选择有坐标的路线点。'
    return
  }
  cameraIntent.recordUserView()
  const version = surfaceVersion
  try {
    const [C, result] = await Promise.all([
      import('cesium'), queryTerrainElevation(dataset, position[0], position[1], 'triangle'),
    ])
    if (disposed || current.isDestroyed() || version !== surfaceVersion) return
    if (!result.valid || result.elevation_m === null) {
      elevationMessage.value = '该观察点没有有效 DEM 高程。'
      return
    }
    const target = C.Cartesian3.fromDegrees(position[0], position[1], result.elevation_m)
    current.camera.flyToBoundingSphere(new C.BoundingSphere(target, 300), {
      offset: new C.HeadingPitchRange(current.camera.heading, C.Math.toRadians(-40), 1800), duration: .8,
    })
    elevationMessage.value = `已定位观察点。DEM 椭球高 ${result.elevation_m.toFixed(2)} m。`
  } catch (cause) {
    if (!disposed && version === surfaceVersion) elevationMessage.value = cause instanceof Error ? cause.message : '观察点定位失败。'
  }
}
function clearSurface(keepReference = false) {
  stopFlight()
  flightPath.value = undefined
  clearSightGraphics()
  viewpointInfo.value = null
  viewpointMessage.value = ''
  missingFeatureHeights.value = []
  if (viewer && !viewer.isDestroyed()) for (const entity of viewpointEntities.keys()) viewer.entities.remove(entity)
  viewpointEntities.clear()
  overlayVersion++
  removeOverlayObserver()
  hideThemes.value = false
  factorLayer.value = null
  if (liveCorridor.value && liveCorridor.value === overlaySelection.value?.result) overlaySelection.value = null
  liveCorridor.value = null
  rgbGrid.value = coverGrid.value = common.value = null
  showCover.value = gridBusy.value = false
  gridNote.value = ''
  coverStatus.value=''
  coverBusy.value=false
  chunked.value=false
  viewPanel.value?.reset()
  surfaceVersion++
  queryVersion++
  imageryRequest++
  imageryLoading.value = false
  if (!keepReference || !routeModel?.reference) {
    routeLayer?.dispose(); routeLayer = undefined
    routeModel = undefined; drapedTrack = undefined
  }
  imageryLayer?.dispose(); imageryLayer = undefined; loadedSurface = undefined; loadedBounds = undefined
  if (ellipsoidImagery && viewer && !viewer.isDestroyed()) viewer.imageryLayers.remove(ellipsoidImagery)
  ellipsoidImagery = undefined
  activeImageryId = undefined
  imagery.value = null; imageryVisible.value = false; imageryMessage.value = '请先加载 DEM，再加载本地影像。'
  surfaceLayer?.dispose(); surfaceLayer = undefined
  chunkLayers.forEach(layer => layer.dispose()); chunkLayers = []
  tinLayer?.dispose(); tinLayer = undefined
  tinVisible.value = false; tinStats.value = null
  selectedDatasetId.value = null; selectedSourceHash.value = null
  previewingSurface.value = false
  surfaceVisible.value = false; surfaceLoading.value = false
  surfaceDetails.value = ''
  elevationMessage.value = '点击三维场景查询已加载 DEM 的高程。'
  queryLongitude.value = ''; queryLatitude.value = ''
}
async function loadSurface(datasetId: string, automatic = false) {
  const current = viewer, trackId = activeTrackId.value
  if (!viewerReady.value || !current || current.isDestroyed() || surfaceLoading.value) return
  clearSurface(true)
  showReferenceRoute()
  const version = surfaceVersion
  surfaceLoading.value = true; surfaceError.value = ''
  let preview: DemSurface | undefined
  try {
    const [product, route] = await Promise.all([
      getDemSurface(datasetId).then(product => {
        // Show a verified single mesh while the independent drape request finishes.
        // Keep picking, imagery and analysis gated on the complete selection.
        if (automatic && trackId && !product.manifest && product.dataset_id === datasetId &&
            !disposed && !current.isDestroyed() && surfaceLoading.value && version === surfaceVersion &&
            activeTrackId.value === trackId) {
          const hash = (product.grid as { source_sha256?: unknown } | null)?.source_sha256
          if (typeof hash !== 'string') throw new Error('DEM 表面缺少源数据哈希')
          preview = parseDemSurface(product.grid, hash)
          surfaceLayer = createDemSurfaceLayer(current, preview)
          surfaceLayer.setVisible(true)
          previewingSurface.value = true
        }
        return product
      }),
      trackId ? getDrapedTrack(trackId, datasetId, bufferM.value, !automatic) : Promise.resolve(null),
    ])
    if (disposed || current.isDestroyed() || version !== surfaceVersion || activeTrackId.value !== trackId) return
    if (product.dataset_id !== datasetId || (route && (route.dataset_id !== datasetId || route.track_id !== trackId))) {
      throw new Error('地形或路线与当前选择不一致')
    }
    if (route && !route.segments.some(run => run.coordinates.length)) throw new Error('这份 DEM 没有可用的贴地轨迹。')
    const currentRoute = currentTrack.route.value
    const model = currentRoute && route ? createSceneRouteModel(currentRoute, route) : undefined
    const sourceHash = (product.grid as { source_sha256?: unknown } | null)?.source_sha256 ?? product.manifest?.source_sha256
    if (typeof sourceHash !== 'string') throw new Error('DEM 表面缺少源数据哈希')
    const bounds = { west: Infinity, south: Infinity, east: -Infinity, north: -Infinity }
    if (product.manifest) {
      if (product.manifest.chunks.length > 64) throw new Error('分块数量超出当前场景加载预算，请缩小数据范围；已有产品未改动。')
      const pending: Array<ReturnType<typeof createDemSurfaceLayer>> = []
      try {
        for (const item of product.manifest.chunks) {
          if (item.status !== 'ready') throw new Error('分块产品不完整，不能显示为完整地形。')
          const { chunk } = await getTerrainChunk(product.product_id, item.key)
          if (disposed || current.isDestroyed() || version !== surfaceVersion) { pending.forEach(layer => layer.dispose()); return }
          if (chunk.format !== 'hikinggis-dem-grid-chunk-v1' || chunk.recipe.source_sha256 !== sourceHash || chunk.recipe.horizontal_crs !== 'EPSG:4326' || chunk.recipe.vertical_datum !== 'WGS84 ellipsoidal height, metres') throw new Error('分块来源或基准不一致。')
          if (!chunk.triangles.length) continue
          const surface = parseDemSurface({ ...chunk, format: 'hikinggis-dem-grid-v1', source_sha256: sourceHash, horizontal_crs: 'EPSG:4326', vertical_datum: 'WGS84 ellipsoidal height, metres', stride_pixels: 1 }, sourceHash)
          extendMeshBounds(bounds, surface.vertices)
          const layer = createDemSurfaceLayer(current, surface); layer.setVisible(true); pending.push(layer)
        }
        if (!pending.length) throw new Error('分块产品没有可显示的有效三角面。')
        if (model && route) showRoute(model, route)
        chunkLayers = pending
      } catch (cause) { pending.forEach(layer => layer.dispose()); throw cause }
    } else {
      const surface = preview ?? parseDemSurface(product.grid, sourceHash)
      extendMeshBounds(bounds, surface.vertices)
      const nextSurface = surfaceLayer ?? createDemSurfaceLayer(current, surface)
      nextSurface.setVisible(true)
      try { if (model && route) showRoute(model, route) } catch (cause) { nextSurface.dispose(); throw cause }
      surfaceLayer = nextSurface; loadedSurface = surface
    }
    chunked.value = !!chunkLayers.length
    loadedBounds = bounds
    surfaceVisible.value = true
    imageryMessage.value = loadedSurface ? '可加载与当前网格对齐的本地 Sentinel-2 影像。' : '当前分块网格暂不支持本地影像贴合。'
    selectedDatasetId.value = datasetId; selectedSourceHash.value = sourceHash
    flightPath.value = model && currentRoute ? createFlightPath(model, currentRoute.analysis.profile) : undefined
    void loadSceneViewpoints(datasetId, sourceHash, bounds, version)
    const drapeNote = route
      ? `贴地采样：${route.sampling_method}，缺失 ${route.missing_count} 点。${route.cache_message || (route.cache_hit === true
        ? '已命中网格产品索引；贴地路线仍重新计算。' : route.cache_hit === false ? '已登记网格产品索引；贴地路线已重新计算。' : '')}`
      : '可以查看匹配的景观成果或查询地表高程。'
    surfaceDetails.value = `${product.product_id} · ${product.source} · ${product.license} · 原生分辨率 ${product.resolution_m ?? '未知'} m。EPSG:4326，WGS84 椭球高（米）。网格范围：经度 ${bounds.west.toFixed(4)} 至 ${bounds.east.toFixed(4)}°，纬度 ${bounds.south.toFixed(4)} 至 ${bounds.north.toFixed(4)}°。地表范围外显示椭球背景。${drapeNote}`
    previewingSurface.value = false
    if (loadedSurface) {
      try {
        const textured = ensureTexturedSurface(current, loadedSurface)
        textured.prepare()
        textured.setVisible(true)
        surfaceLayer?.setVisible(false)
      } catch {
        imageryLayer?.dispose()
        imageryLayer = undefined
        surfaceLayer?.setVisible(true)
        gridNote.value = '浏览器不支持多层纹理，保留 DEM 原始地表。'
      }
      await nextTick()
      if (version !== surfaceVersion || disposed || current.isDestroyed()) return
      if (!automatic || cameraIntent.allowsAutomaticFit()) fitLocalGrid(current, loadedSurface, bounds)
    } else if (automatic) frameRouteAutomatically(0)
    else resetView()
    await restoreImagery()
  } catch {
    if (!disposed && version === surfaceVersion) {
      if (preview) {
        surfaceLayer?.dispose()
        surfaceLayer = undefined
        previewingSurface.value = false
      }
      surfaceError.value = trackId ? '本地 DEM 加载失败，当前显示未贴地参考线。' : '本地 DEM 加载失败，当前显示椭球背景。'
      if (!automatic) resetView()
    }
  } finally { if (!disposed && version === surfaceVersion) surfaceLoading.value = false }
}
async function requestGrid(datasetId: string) {
  if (gridLoading.value) return
  gridLoading.value = true
  gridMessage.value = '正在检查已有成果并提交任务…'
  try {
    const result = await createTerrainGrid(datasetId)
    if (!disposed) gridMessage.value = result.reused ? '已复用校验通过的本地网格，可直接加载。' : `已提交网格任务 ${result.job_id}，请在空间数据目录查看任务状态；完成后加载 DEM 与路线。`
  } catch (cause) {
    if (!disposed) gridMessage.value = cause instanceof Error ? cause.message : '网格任务提交失败。'
  } finally { if (!disposed) gridLoading.value = false }
}
watch(queryMethod, () => { queryVersion++; elevationMessage.value = '采样方法已更改，请重新点击场景查询。' })
watch(colorMode, () => { if (routeModel && !routeModel.reference) showRoute(routeModel, drapedTrack) })
watch([activeTrackId, bufferM, viewerReady], async ([trackId, buffer, ready], previous, onCleanup) => {
  const version = ++matchVersion
  clearSurface()
  if (trackId !== previous?.[0]) {
    cameraIntent.routeChanged()
    selectedProfile.value = null
    activeFeatureLabel.value = ''
    routeVisible.value = startVisible.value = endVisible.value = featuresVisible.value = true
  }
  surfaceError.value = ''; gridMessage.value = ''; tinError.value = ''
  candidates.value = []
  if (!ready) return
  if (!trackId) {
    const selection = overlaySelection.value
    if (selection?.kind === 'viewshed') {
      matchMessage.value = '正在读取视域成果对应的本地地表。'
      await loadSurface(selection.result.dataset_id, true)
      if (version === matchVersion) matchMessage.value = selectedDatasetId.value ? '当前地表对应所选视域成果。' : '视域成果需要已登记的本地地表网格。'
      return
    }
    matchMessage.value = '导入或从空间数据目录读取路线后，可检查本地 DEM 覆盖。'
    drawProfileCursor()
    resetView()
    await restoreImagery()
    return
  }
  showReferenceRoute()
  if (previous?.[2] || trackId !== previous?.[0]) {
    frameRouteAutomatically(previous?.[0] ? cameraDuration(.8) : 0)
  }
  const controller = new globalThis.AbortController()
  onCleanup(() => controller.abort())
  matchMessage.value = '正在等待本地目录并检查当前路线的 DEM 覆盖…'
  try {
    const result = await getTerrainCandidates(trackId, buffer, controller.signal)
    if (disposed || version !== matchVersion) return
    candidates.value = result.candidates
    if (!result.candidates.some(hasRouteCoverage)) {
      matchMessage.value = '本地 DEM 未覆盖当前路线。显示椭球与未贴地参考线，在线底图不提供高程。可在空间目录登记合法 DEM 并生成网格。'
      await restoreImagery()
      return
    }
    matchMessage.value = '已找到覆盖当前路线的 DEM；正在检查已登记网格。'
    const { products } = await getCatalogProducts()
    if (disposed || version !== matchVersion) return
    const previousDem = sharedAnalysis.find(trackId)
    const same = previousDem && result.candidates.find(c => c.dataset_id === previousDem.dataset && c.coverage?.route_coverage_ratio === 1)
    const datasetId = automaticDem(same ? [same] : result.candidates, products) ?? automaticDem(result.candidates, products)
    matchMessage.value = result.candidates.some(c => c.coverage?.route_coverage_ratio === 1)
      ? '已有路线覆盖。缺少兼容网格或存在同等候选，请在地形面板生成或选择网格。'
      : '本地 DEM 仅部分覆盖路线。保留完整参考线，可在地形面板手动查看覆盖段。'
    if (datasetId) await loadSurface(datasetId, true)
    else await restoreImagery()
  } catch (cause) {
    if (disposed || version !== matchVersion) return
    matchMessage.value = cause instanceof ApiError && cause.code === 'CATALOG_MISSING'
      ? '本机尚未配置空间数据目录，当前显示未贴地参考线。'
      : '暂时无法检查本地 DEM 覆盖，当前显示未贴地参考线。可检查数据配置后重试。'
  }
}, { immediate: true })
async function toggleTin() {
  if (!viewer || viewer.isDestroyed() || tinLoading.value) return
  if (!selectedDatasetId.value || !selectedSourceHash.value) { tinError.value = '请先加载匹配的本地 DEM，再检查 TIN。'; return }
  if (tinLayer?.visible) { tinLayer.setVisible(false); tinVisible.value = false; return }
  const current = viewer
  const version = surfaceVersion
  const sourceHash = selectedSourceHash.value
  tinLoading.value = true
  tinError.value = ''
  try {
    if (!tinLayer) {
      const [data, metadata] = await getTinData()
      if (disposed || current.isDestroyed() || version !== surfaceVersion) return
      if ((metadata as { input_sha256?: string }).input_sha256 !== sourceHash) throw new Error('TIN 源 DEM 与当前地表不一致，不能叠加。')
      const parsed = parseTin(data, metadata)
      tinLayer = createTinLayer(current, parsed)
      tinStats.value = parsed.stats
    }
    if (version !== surfaceVersion || !tinLayer) return
    tinLayer.setVisible(true)
    tinVisible.value = tinLayer.visible
  } catch (cause) {
    tinError.value = cause instanceof Error ? cause.message : 'TIN 加载失败，请检查本地数据。'
  } finally { if (!disposed) tinLoading.value = false }
}
onMounted(() => {
  window.addEventListener('keydown', sceneKey, true)
  window.addEventListener('offline', onlineConnectionLost)
  window.addEventListener('online', onlineConnectionRestored)
  document.addEventListener('visibilitychange', pauseBackgroundFlight)
  reducedMotion.addEventListener('change', updateReducedMotion)
  void initialize()
  void getDemStatus().then(status => { if (!disposed) dem.value = status }).catch(cause => { if (!disposed) demError.value = cause instanceof Error ? cause.message : '无法读取 DEM 状态' })
})
onBeforeUnmount(() => {
  closeOnlineBase()
  window.removeEventListener('offline', onlineConnectionLost)
  window.removeEventListener('online', onlineConnectionRestored)
  disposed = true
  window.removeEventListener('keydown', sceneKey, true)
  document.removeEventListener('visibilitychange', pauseBackgroundFlight)
  reducedMotion.removeEventListener('change', updateReducedMotion)
  artifactRequest?.abort()
  observer?.disconnect()
  queryHandler?.destroy()
  queryHandler = undefined
  clearSurface()
  if (viewer && !viewer.isDestroyed()) {
    const canvas = viewer.scene.canvas
    const context = canvas.getContext('webgl2') ?? canvas.getContext('webgl')
    const release = context?.getExtension('WEBGL_lose_context')
    viewer.destroy()
    if (context && !context.isContextLost()) release?.loseContext()
  }
  viewer = undefined
})
</script>

<template>
  <MapWorkbench
    class="card-workbench scene-workbench"
    single-panel-toggle
    title="三维场景"
    :context="(currentRouteName || '未导入路线') + ' · ' + backdrop + (onlinePhase === 'online' ? ' / 天地图背景' : '')"
    panel-title="场景与图层"
    help="拖动旋转或倾斜，滚轮缩放。点击路线定位剖面；有本地 DEM 时，点击地表查询高程。"
  >
    <template #map>
      <div class="scene-main">
        <div class="scene-viewport">
          <div
            ref="host"
            class="scene-viewer"
            aria-label="独立 Cesium 三维地球"
            @pointerdown.capture="scenePointerDown"
            @pointermove.capture="scenePointerMove"
            @wheel.passive="keepUserCameraView"
          />
          <p
            v-if="error"
            class="scene-map-error"
            role="alert"
          >
            {{ error }}
          </p>
          <p
            v-if="losMode || pickingView"
            class="scene-map-prompt"
            role="status"
          >
            {{ pickingView ? '请选择视域观察点' : losMode === 'A' ? '请选择第一个点' : '请选择第二个点' }} · Esc 退出选点
          </p>
          <SceneMapLegend
            :grid="gridAvailable"
            :mode="gridMode"
            :locked="gridLocked"
            :groups="mapKeys"
            :has-themes="hasThemes"
            :hide-themes="hideThemes"
            @theme="hideThemes = !hideThemes"
            :summary="gridSummary"
            :note="gridNote"
            @choose="chooseSurface"
            @reset="fitGrid()"
          />
        </div>
        <SceneProfilePanel
          v-if="activeTrackId"
          ref="profilePanel"
          :analysis="currentTrack.route.value?.analysis ?? null"
          :selected="selectedProfile"
          :position-note="[flightActive && `当前里程 ${(flightProfileDistance / 1000).toFixed(3)} km`, activeFeatureLabel, profilePositionNote].filter(Boolean).join(' · ')"
          @hover="!flightPlaying && selectProfile($event)"
          @select="selectFromChart"
        />
      </div>
    </template>
    <template #tools>
      <button
        type="button"
        @click="resetView"
      >
        复位视角
      </button>
    </template>
    <template #sidebar-header>
      <div
        class="scene-tabs"
        role="tablist"
        aria-label="三维场景工具"
      >
        <button
          v-for="(tab, index) in sceneTabs"
          :id="sceneTabId + '-tab-' + tab.id"
          :key="tab.id"
          type="button"
          role="tab"
          :aria-controls="sceneTabId + '-panel-' + tab.id"
          :aria-selected="sceneTab === tab.id"
          :tabindex="sceneTab === tab.id ? 0 : -1"
          @click="activateSceneTab(tab.id)"
          @keydown="sceneTabKey($event, index)"
        >
          {{ tab.label }}
        </button>
      </div>
    </template>
    <section
      v-show="sceneTab === 'layers'"
      :id="sceneTabId + '-panel-layers'"
      class="scene-tab-panel"
      role="tabpanel"
      :aria-labelledby="sceneTabId + '-tab-layers'"
    >
      <div
        v-if="!selectedDatasetId"
        class="scene-layer-hint"
      >
        <p>{{ terrainStatus }}</p>
        <ReviewSample v-if="!activeTrackId" />
        <button
          type="button"
          @click="activateSceneTab('terrain', true)"
        >
          打开地形设置
        </button>
      </div>
      <WorkbenchCard
        v-if="selectedDatasetId"
        title="地形与路线图层"
        static-section
      >
        <template #help>
          <MetricHelp
            label="轨迹着色"
            explanation="默认一条高对比玫红实线，便于从远处找到路线。按坡度分色用于看局部起伏。三维轨迹高度由本地 DEM 计算。"
          />
        </template>
        <fieldset
          class="scene-visibility"
          aria-label="显示地形与路线图层"
        >
          <label class="scene-check"><input
            v-model="surfaceVisible"
            type="checkbox"
            @change="syncSurfaceVisibility"
          > 本地 DEM 表面</label>
          <label
            v-if="activeTrackId"
            class="scene-check"
          ><input
            v-model="routeVisible"
            type="checkbox"
            @change="routeLayer?.setRouteVisible(routeVisible)"
          > 贴地路线</label>
          <label
            v-if="activeTrackId"
            class="scene-check"
          ><input
            v-model="startVisible"
            type="checkbox"
            @change="routeLayer?.setStartVisible(startVisible)"
          > 起点</label>
          <label
            v-if="activeTrackId"
            class="scene-check"
          ><input
            v-model="endVisible"
            type="checkbox"
            @change="routeLayer?.setEndVisible(endVisible)"
          > 终点</label>
          <label
            v-if="activeTrackId"
            class="scene-check"
          ><input
            v-model="featuresVisible"
            type="checkbox"
            @change="routeLayer?.setFeaturesVisible(featuresVisible)"
          > 路线特征点</label>
        </fieldset>
        <p v-if="featuresVisible && missingFeatureHeights.length">
          {{ missingFeatureHeights.join('、') }}所在位置无有效 DEM 贴地高程，可在 GPS 剖面中查看。
        </p>
        <label
          v-if="activeTrackId"
          class="scene-input"
        >
          轨迹着色方式
          <select v-model="colorMode">
            <option value="single">高对比单色</option>
            <option value="slope">按坡度分色</option>
          </select>
        </label>
      </WorkbenchCard>
      <WorkbenchCard
        title="地球底图"
        static-section
      >
        <p
          class="workbench-status"
          aria-live="polite"
        >
          {{ onlineMessage || '当前使用本地场景。全球离线概览只有 z0–z2，近看没有更多细节。' }}
          {{ meshStatus }}
          <span v-if="onlinePhase === 'fallback'">若反复失败，请检查网络、Key 和域名白名单。</span>
        </p>
        <details v-if="!basemapKey">
          <summary>高清在线底图 · 天地图</summary>
          <p>将天地图加为当前三维场景的地球背景，最高请求 z18。保留路线、地形和分析图层；常规网格按视区叠加纹理，分块网格可能遮挡地球背景。开启后天地图会收到当前视图的瓦片编号，可推知查看区域，不发送 GPX 文件。</p>
          <TiandituKeyControls
            label="启用天地图背景"
            :disabled="!overviewReady || !viewerReady"
          />
        </details>
        <button
          v-else
          type="button"
          @click="selectBasemap()"
        >
          切回本地底图（二维和三维）
        </button>
      </WorkbenchCard>
      <WorkbenchCard
        title="本地遥感影像"
        static-section
      >
        <template #help>
          <MetricHelp
            label="本地遥感影像"
            explanation="影像从本机加载。当前地表可用时，影像按位置覆盖到匹配的本地 DEM；可切换显示或调整透明度。"
            :calculation="imageryProvenance"
          />
        </template>
        <label
          v-if="products.length"
          class="scene-input"
        >本机影像
          <select v-model="productId">
            <option value="">既有本机 Sentinel-2</option>
            <option
              v-for="item in products"
              :key="item.id"
              :value="item.id"
              :disabled="!imageryIsReady(item)"
            >{{ item.acquired.slice(0, 10) }} · {{ item.kind === 'local_geotiff' ? item.local_source.source_id : item.id.slice(0, 8) }} · {{ imageryAvailabilityLabels[item.availability] }}</option>
          </select>
        </label>
        <p
          v-if="imageryCatalogError"
          class="workbench-status"
          role="status"
        >
          {{ imageryCatalogError }} 可尝试加载既有本机影像。
        </p>
        <button
          type="button"
          class="gis-primary scene-layer-action"
          :disabled="gridLocked || !viewerReady || (productId ? !selectedImageryReady : !selectedDatasetId)"
          aria-describedby="scene-imagery-status"
          @click="loadImagery(productId)"
        >
          {{ productId ? '加载所选本地影像' : '加载既有本机 Sentinel-2 影像' }}
        </button>
        <p
          id="scene-imagery-status"
          class="workbench-status"
          aria-live="polite"
        >
          {{ previewingSurface ? '路线贴地完成后可加载本地影像。' : imageryMessage }}
          <span v-if="selectedImagery && !selectedImageryReady">请在遥感数据页核对文件并刷新目录。</span>
        </p>
        <template v-if="imagery">
          <p
            v-if="imageryVisible && imagery.attribution"
            class="scene-credit"
          >
            {{ imagery.attribution }}
          </p>
          <label class="scene-check"><input
            v-model="imageryVisible"
            type="checkbox"
          >显示本地影像</label>
          <label class="scene-input">影像不透明度 {{ Math.round(imageryOpacity * 100) }}% <input
            v-model.number="imageryOpacity"
            type="range"
            min="0"
            max="1"
            step="0.05"
          ></label>
        </template>
      </WorkbenchCard>
      <WorkbenchCard
        title="土地覆盖分类"
        static-section
      >
        <button
          class="toggle-cover"
          :disabled="!gridAvailable || gridLocked"
          @click="chooseSurface(showCover ? (imageryVisible ? 'rgb' : 'dem') : 'cover')"
        >
          {{ showCover ? '关闭分类' : '显示本地 WorldCover' }}
        </button>
        <p role="status">
          {{ chunked ? '分块 DEM 暂不支持分类贴图，请转二维查看。' : !gridAvailable ? '请先显示本地 DEM。' : coverStatus || '地图内可切换真彩、分类或对照，相机保持原位。' }}
        </p>
        <button
          v-if="chunked"
          @click="$emit('landscape')"
        >
          打开二维景观分析
        </button>
        <label
          v-if="gridMode === 'compare'"
          class="scene-input"
        >
          分类不透明度 {{ coverStrength }}%
          <input
            v-model.number="coverStrength"
            aria-label="分类不透明度"
            type="range"
            min="0"
            max="100"
            step="5"
          >
        </label>
        <template v-if="cover && coverGrid">
          <p>{{ cover.source }} · {{ cover.nominal_resolution_m }} m · {{ cover.license }} · {{ cover.attribution }}</p>
          <p>分类 {{ coverGrid.intersection_pixels.toLocaleString() }} / {{ coverGrid.valid_dem_pixels.toLocaleString() }} 个有效 DEM 像元。</p>
          <p v-if="common">
            三层共同覆盖 {{ common.shared_pixels.toLocaleString() }} 个像元。适配只改变视窗，空洞仍保留。
          </p>
        </template>
      </WorkbenchCard>
      <WorkbenchCard
        title="景观成果叠加"
        static-section
      >
        <p role="status">
          {{ overlayMessage }}
        </p>
        <div class="workbench-actions">
          <button
            type="button"
            @click="$emit('landscape')"
          >
            打开景观分析
          </button>
          <button
            type="button"
            :disabled="artifactBusy"
            @click="listSceneArtifacts"
          >
            读取已保存成果
          </button>
          <button
            v-if="sceneLandscapeSelection"
            type="button"
            @click="viewPanel?.reset(); overlaySelection = sceneLandscapeSelection; overlayVisible = true"
          >
            使用本次会话成果
          </button>
        </div>
        <label
          v-if="artifacts.length"
          class="scene-input"
        >
          本地成果
          <select
            v-model="artifactId"
            :disabled="artifactBusy"
            @change="chooseSceneArtifact"
          >
            <option value="">请选择成果</option>
            <option
              v-for="item in artifacts"
              :key="item.artifact_id"
              :value="item.artifact_id"
              :disabled="item.status !== 'ready'"
            >
              {{ item.kind === 'viewshed' ? '视域' : '路线周边统计' }} · {{ item.created_at }} · {{ item.status === 'ready' ? '可用' : '待核验' }}
            </option>
          </select>
        </label>
        <p
          v-if="artifactMessage"
          role="status"
        >
          {{ artifactMessage }}
        </p>
        <template v-if="overlayLegend.length">
          <label class="scene-check"><input
            v-model="overlayVisible"
            type="checkbox"
          >显示景观叠加</label>
          <label class="scene-input">叠加透明度
            <input
              v-model.number="overlayOpacity"
              type="range"
              min="0"
              max="1"
              step=".05"
            >
          </label>
          <p v-if="overlaySelection?.kind === 'viewshed'">
            观察高度 {{ overlaySelection.result.parameters.observer_height_m }} m
          </p>
          <p>{{ overlayNote }}</p>
        </template>
      </WorkbenchCard>
      <WorkbenchCard
        title="TIN 线框"
        static-section
      >
        <template #help>
          <MetricHelp
            label="TIN 线框"
            explanation="TIN 是 DEM 的稀疏采样表达，与全分辨率地表可能有高差。线框仅在显示时抬高 2 米以减少重叠，不改变源高程。"
          />
        </template>
        <button
          type="button"
          class="scene-layer-action"
          :disabled="!viewerReady || tinLoading || !selectedDatasetId"
          :aria-pressed="tinVisible"
          :aria-describedby="selectedDatasetId ? undefined : 'scene-tin-requirement'"
          @click="toggleTin"
        >
          {{ tinLoading ? '正在加载 TIN…' : tinVisible ? '关闭 TIN 线框' : '显示 TIN 线框' }}
        </button>
        <p
          v-if="!selectedDatasetId"
          id="scene-tin-requirement"
        >
          请先加载匹配的本地 DEM，再显示 TIN 线框。
        </p>
        <p v-if="tinStats">
          {{ tinStats.source }} · {{ tinStats.resolution }} · {{ tinStats.vertexCount }} 个顶点 / {{ tinStats.triangleCount }} 个三角形 · 采样间隔 {{ tinStats.samplingStridePixels }} 像元
        </p>
        <p
          v-if="tinError"
          role="alert"
          class="scene-error"
        >
          {{ tinError }}
        </p>
      </WorkbenchCard>
    </section>
    <section
      v-show="sceneTab === 'terrain'"
      :id="sceneTabId + '-panel-terrain'"
      class="scene-tab-panel"
      role="tabpanel"
      :aria-labelledby="sceneTabId + '-tab-terrain'"
    >
      <WorkbenchCard
        title="地形数据"
        static-section
      >
        <template #help>
          <MetricHelp
            label="地形配置"
            :explanation="surfaceDetails || '默认缓冲 3000 m；在空间目录中选择覆盖当前路线的本地 DEM。'"
            :calculation="surfaceDetails ? '默认缓冲 3000 m；在空间目录中选择覆盖当前路线的本地 DEM。' : undefined"
          />
        </template>
        <label class="scene-buffer">
          地形缓冲距离（m）
          <input
            v-model.number.lazy="bufferM"
            type="number"
            min="1"
            max="50000"
            step="100"
          >
        </label>
        <p
          class="workbench-status scene-terrain-status"
          role="status"
        >
          {{ terrainStatus }}
        </p>
        <template v-if="activeTrackId && !selectedDatasetId">
          <div class="workbench-actions">
            <button
              type="button"
              @click="$emit('analysis')"
            >
              返回路线分析
            </button>
            <button
              type="button"
              :disabled="!viewerReady"
              @click="resetView"
            >
              定位路线范围
            </button>
          </div>
        </template>
        <div
          v-for="candidate in candidates"
          :key="candidate.dataset_id"
          class="scene-candidate"
        >
          <div
            v-if="candidate.coverage"
            class="scene-candidate-head"
          >
            <strong>{{ candidate.source }}</strong>
            <MetricHelp
              label="覆盖率"
              explanation="路线长度和缓冲区范围的有效覆盖由 DEM 样点估计，不是逐像元实测值。"
            />
            <p>
              路线有效覆盖 {{ candidate.coverage.route_coverage_ratio === null ? '无可计算长度' : `${(candidate.coverage.route_coverage_ratio * 100).toFixed(1)}%` }}，缓冲区面积有效覆盖 {{ (candidate.coverage.aoi_coverage_ratio * 100).toFixed(1) }}%（采样估计）。
              {{ candidate.coverage_status === 'full' ? '采样点完整覆盖。' : candidate.coverage_status === 'none' ? '采样点无覆盖。' : candidate.coverage_status === 'undetermined' ? '路线覆盖无法确定。' : '采样点部分覆盖。' }}
            </p>
          </div>
          <p v-else>
            {{ candidate.message || '候选数据暂不可用。' }}
          </p>
          <div
            v-if="hasRouteCoverage(candidate)"
            class="workbench-actions"
          >
            <button
              type="button"
              :disabled="surfaceLoading"
              @click="loadSurface(candidate.dataset_id)"
            >
              {{ surfaceError ? '重试加载该 DEM 与路线' : '加载该 DEM 与路线' }}
            </button>
            <button
              type="button"
              :disabled="gridLoading"
              @click="requestGrid(candidate.dataset_id)"
            >
              生成或复用本地 DEM 网格
            </button>
          </div>
        </div>
        <p
          v-if="gridMessage"
          aria-live="polite"
        >
          {{ gridMessage }}
        </p>
      </WorkbenchCard>
      <WorkbenchCard
        title="数据来源与空间目录"
        static-section
      >
        <template #help>
          <MetricHelp
            label="数据来源"
            explanation="离线概览使用 Natural Earth II（公共领域）。启用在线底图后使用天地图。两者都不提供高度。"
            :calculation="dem?.available ? [dem.source, dem.license, dem.crs, dem.vertical_datum].filter(Boolean).join(' · ') : undefined"
          />
        </template>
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
          <p>{{ dem.available ? '后端另行配置的分析 DEM 可用；三维地表以所选空间目录记录为准。' : '后端分析 DEM 尚未配置；可使用上方空间目录候选。' }}</p>
        </template>
        <DataCatalog />
      </WorkbenchCard>
    </section>
    <section
      v-show="sceneTab === 'analysis'"
      :id="sceneTabId + '-panel-analysis'"
      class="scene-tab-panel"
      role="tabpanel"
      :aria-labelledby="sceneTabId + '-tab-analysis'"
    >
      <SceneLocalAnalysis
        ref="localPanel"
        :dataset="selectedDatasetId"
        :hash="selectedSourceHash"
        :track="activeTrackId"
        :chunked="chunked"
        :surface="surfaceVisible"
        :corridor-active="corridorActive"
        :overlay-busy="overlaySelection?.kind === 'viewshed' || !!overlaySelection?.result.persisted"
        @factor="displayFactor"
        @opacity="setStrength"
        @corridor="displayCorridor"
        @landscape="$emit('landscape')"
      />
      <SceneViewshed
        ref="viewPanel"
        :dataset="selectedDatasetId"
        :hash="selectedSourceHash"
        :track="activeTrackId"
        :chunked="chunked"
        :picking="pickingView"
        @landscape="$emit('landscape')"
        @display="displayView"
        @pick="pickingView=$event; if ($event) {losPanel?.cancel(); pauseFlight()}"
      >
        <p role="status">
          {{ overlayMessage }}
        </p>
        <label><input
          v-model="overlayVisible"
          type="checkbox"
        > 显示分析贴图</label>
      </SceneViewshed>
      <SceneLineOfSight
        ref="losPanel"
        :dataset-id="selectedDatasetId"
        :source-hash="selectedSourceHash"
        @mode="losMode = $event; if ($event) { if(pickingView) viewPanel?.cancel(); pauseFlight() }"
        @preview="previewSight"
        @result="showSight"
      />
      <WorkbenchCard
        title="高程与定位"
        static-section
      >
        <template #help>
          <MetricHelp
            label="高程查询"
            explanation="网格三角面结果与贴地路线使用相同地表；栅格双线性与最近邻提供不同的采样方法。"
          />
        </template>
        <p>{{ pickingView ? '左键选择观察点' : losMode ? `左键通视选点 ${losMode}` : selectedDatasetId ? '左键高程查询 · 点击路线或特征点定位剖面。' : '地表高程查询需要匹配的本地 DEM。' }}</p>
        <div
          v-if="selectedDatasetId"
          class="workbench-actions"
        >
          <button
            v-if="activeTrackId"
            type="button"
            @click="focusRoutePoint('highest')"
          >
            定位路线最高点
          </button>
          <button
            v-if="activeTrackId"
            type="button"
            @click="focusRoutePoint('lowest')"
          >
            定位路线最低点
          </button>
          <button
            v-if="selectedDatasetId"
            type="button"
            @click="focusRoutePoint('selected')"
          >
            定位输入的观察点
          </button>
        </div>
        <label
          v-if="selectedDatasetId"
          class="scene-input"
        >
          高程查询方法
          <select v-model="queryMethod">
            <option value="triangle">网格三角面（与贴地一致）</option>
            <option value="bilinear">栅格双线性</option>
            <option value="nearest">栅格最近邻</option>
          </select>
        </label>
        <form
          v-if="selectedDatasetId"
          class="scene-coordinate-form"
          @submit.prevent="queryEnteredPosition"
        >
          <label class="scene-input">经度（°） <input
            v-model="queryLongitude"
            type="number"
            step="any"
            min="-180"
            max="180"
          ></label>
          <label class="scene-input">纬度（°） <input
            v-model="queryLatitude"
            type="number"
            step="any"
            min="-90"
            max="90"
          ></label>
          <button type="submit">
            查询指定位置
          </button>
        </form>
        <p aria-live="polite">
          {{ elevationMessage }}
        </p>
      </WorkbenchCard>
      <WorkbenchCard
        v-if="viewpointInfo || viewpointMessage"
        title="场景观景点"
        static-section
      >
        <p v-if="viewpointInfo">
          <strong>{{ viewpointInfo.name }}</strong> · {{ viewpointInfo.category }}
        </p>
        <p v-if="viewpointInfo?.note">
          {{ viewpointInfo.note }}
        </p>
        <p v-if="viewpointMessage">
          {{ viewpointMessage }}
        </p>
      </WorkbenchCard>
      <SceneFlightPanel
        v-model:speed="flightSpeed"
        v-model:height="flightHeight"
        v-model:perspective="flightPerspective"
        :enabled="!!flightPath"
        :playing="flightPlaying"
        :active="flightActive"
        :reduced="reduceFlight"
        :distance="flightDistance"
        :total="flightPath?.total ?? 0"
        :profile-distance="flightProfileDistance"
        :message="flightMessage"
        @toggle="toggleFlight"
        @stop="stopFlight"
        @next="jumpFlight"
        @seek="seekFlight"
      />
    </section>
    <p
      v-if="error"
      role="alert"
      class="scene-error"
    >
      {{ error }}
    </p>
  </MapWorkbench>
</template>

<style scoped>
.scene-workbench :deep(.gis-map) { display: flex; flex-direction: column-reverse; }
.scene-workbench :deep(.gis-map-header) { flex: none; position: relative; inset: auto; align-items: center; padding: 5px 10px; background: var(--paper); border-bottom: 1px solid var(--gis-line); }
.scene-workbench :deep(.gis-map-title) { flex: 1; max-width: none; padding: 0 4px; border: 0; }
.scene-workbench :deep(.gis-map-title h2) { font-size: 15px; }
.scene-workbench :deep(.gis-map-title p) { margin-top: 1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.scene-workbench :deep(.gis-map-content) { flex: 1; height: auto; min-height: 0; }
.scene-workbench :deep(.gis-tools button) { min-height: 34px; }
@media (max-width: 760px) {
  .scene-workbench :deep(.gis-map-header) { flex-direction: row; flex-wrap: wrap; gap: 3px; }
  .scene-workbench :deep(.gis-map-title) { min-width: 7rem; }
  .scene-workbench :deep(.gis-map-title p) { display: none; }
  .scene-workbench :deep(.gis-tools button) { padding-inline: 7px; }
}
.scene-workbench :deep(.gis-sidebar) { background: var(--paper); }
.scene-workbench :deep(.gis-sidebar-head) { display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; padding: 9px 12px 7px; }
.scene-tabs { display: grid; grid-template-columns: repeat(3, minmax(0,1fr)); gap: 3px; padding: 3px; border: 1px solid var(--gis-line); border-radius: 8px; background: #edf2ef; }
.scene-workbench .scene-tabs button { min-height: 34px; padding: 4px; border-color: transparent; background: transparent; }
.scene-workbench .scene-tabs button[aria-selected='true'] { border-color: #b4c9bc; background: #fff; color: #245341; font-weight: 700; }
.scene-tab-panel { padding: 3px 0 8px; }
.scene-layer-hint { padding: 7px 13px 12px; border-bottom: 1px solid var(--gis-line); font-size: 13px; }
.scene-layer-hint p { margin: 3px 0 7px; }
.scene-candidate-head { display: flex; align-items: center; flex-wrap: wrap; }
.scene-candidate-head p { flex-basis: 100%; margin: 0; }
.scene-map-prompt { position: absolute; top: 76px; left: 50%; transform: translateX(-50%); z-index: 1; margin: 0; width: max-content; max-width: calc(100% - 24px); padding: 7px 12px; border-radius: 7px; background: #18332a; color: white; font-size: 13px; pointer-events: none; }
@media (max-width: 760px) { .scene-map-prompt { top: 116px; } }
.scene-main { display: flex; flex-direction: column; height: 100%; min-width: 0; }
.scene-main:has(.scene-profile-expanded) { overflow-y: auto; }
.scene-main:has(.scene-profile-expanded) .scene-viewport { min-height: 355px; }
@media (max-height: 640px) {
  .scene-workbench:not(:fullscreen):not(.css-fullscreen) {
    margin: 4px;
    height: max(324px, calc(100dvh - var(--header-height, 46px) - 8px));
  }
}
.scene-viewport { flex: 1; min-height: 0; position: relative; display: flex; flex-direction: column; }
.scene-viewer { min-height: 0; flex: 1; background: #0c1722; position: relative; }
.scene-viewer :deep(.cesium-viewer),.scene-viewer :deep(.cesium-viewer-cesiumWidgetContainer),.scene-viewer :deep(.cesium-widget),.scene-viewer :deep(canvas) { width: 100%; height: 100%; }
.scene-viewer :deep(.cesium-widget-credits) { position: absolute; bottom: 0; }
.scene-map-error { position: absolute; top: 45%; inset-inline: 16px; padding: 12px; background: #f8faf6; color: #8f3127; }
.scene-error { color: #8f3127; }
.card-workbench.gis-workbench :deep(button:disabled) { color: #53645c; background: #e8ede9; border-color: #c6d0c9; opacity: 1; cursor: not-allowed; box-shadow: none; }
.scene-buffer { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.scene-buffer input { flex: none; }
.scene-credit { font-size: 12px; color: var(--gis-muted); overflow-wrap: anywhere; }
.scene-input { display: grid; gap: 4px; margin-bottom: 8px; min-width: 0; }
.scene-input input:not([type=range]), .scene-input select, .scene-buffer input {
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--gis-line);
  border-radius: 7px;
  background: #fff;
  color: var(--gis-ink);
}
.scene-buffer input { width: 84px; }
.scene-check { display: flex; align-items: center; gap: 6px; min-height: 36px; }
.scene-check input, .scene-input input[type=range] { accent-color: var(--gis-green); }
.scene-visibility, .scene-coordinate-form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px 9px; }
.scene-visibility { padding: 0; margin: 0; border: 0; min-width: 0; }
.scene-coordinate-form button { grid-column: 1 / -1; justify-self: start; }
.scene-source { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 5px 10px; }
.scene-source dt { color: var(--gis-muted); }
.scene-source dd { margin: 0; }
.scene-candidate + .scene-candidate { border-top: 1px solid var(--line); }
</style>
