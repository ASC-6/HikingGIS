<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import 'cesium/Build/Cesium/Widgets/widgets.css'
import { ArcType, BoundingSphere, Cartesian3, Cartographic, Color, ConstantPositionProperty, ConstantProperty, HeadingPitchRange, Matrix4, Math as CesiumMath, Rectangle, type Entity, type ImageryLayer, type Viewer } from 'cesium'
import { ApiError, getDemStatus, getTinData, getTerrainCandidates, getCatalogProducts, getDemSurface, getTerrainChunk, getDrapedTrack, queryTerrainElevation, createTerrainGrid, getLocalImagery, localImageryUrl, type DemCandidate, type DemStatus, type DrapedTrack, type LocalImageryStatus, type ProfilePoint } from '../api'
import { createTinLayer, parseTin, type TinData } from '../tinLayer'
import { createDemSurfaceLayer, parseDemSurface, type DemSurface } from '../demSurfaceLayer'
import { createDrapedRouteLayer, REFERENCE_ROUTE_COLOR, type SceneRouteFeature } from '../drapedRouteLayer'
import { buildSlopeSections, createSceneRouteModel, NO_SLOPE_COLOR, type SceneRouteModel } from '../sceneRouteModel'
import { pickedProfile, pickedRoutePosition, sceneClickAction } from '../scenePick'
import { SLOPE_COLORS } from '../chartModel'
import { getLandscapeArtifacts, getSceneLandscapeArtifact, type LandscapeArtifact, type SceneLandscapeResult } from '../api'
import { boundsOverlap, landscapeOverlayIssue, sceneLandscapeSelection, sceneLandscapeTexture } from '../sceneLandscape'
import { viewshedObserver } from '../landscapeLayers'
import { getViewpoints, type LineOfSightResult, type ViewpointFeature } from '../api'
import { drawSightResult } from '../sceneLineOfSight'
import { advanceFlightDistance, createFlightPath, flightDistanceForVertex, flightFrame, type FlightPath, type FlightSpeed } from '../sceneFlight'
import { createSceneCameraIntent, showSceneProfileCursor } from '../sceneView'
import { parseQueryCoordinates } from '../terrainCoordinates'
import { createTexturedDemSurfaceLayer } from '../texturedDemSurfaceLayer'
import DataCatalog from './DataCatalog.vue'
import WorkbenchCard from './WorkbenchCard.vue'
import { currentTrack } from '../currentTrack'
import { automaticDem, extendMeshBounds, hasRouteCoverage } from '../sceneTerrain'
import type { MapBounds } from '../routeMap'
import { sentinelRequest } from '../api'
import { imageryMatchesRoute, publicAOIId, sceneSelections, type Library, type DisplayProduct } from '../sentinel'
import MapWorkbench from './MapWorkbench.vue'
import SceneProfilePanel from './SceneProfilePanel.vue'
import SceneLineOfSight from './SceneLineOfSight.vue'
import SceneFlightPanel from './SceneFlightPanel.vue'

defineEmits<{ analysis: []; landscape: [] }>()
const host = ref<HTMLDivElement | null>(null)
const viewerReady = ref(false)
const activeTrackId = computed(() => currentTrack.route.value ? currentTrack.currentTrackId.value : null)
const imageryKey = computed(() => activeTrackId.value ?? publicAOIId)
const currentRouteName = computed(() => currentTrack.route.value?.name)
const productId = ref('')
const products = ref<DisplayProduct[]>([])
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
const gridLoading = ref(false)
const gridMessage = ref('')
const imagery = ref<LocalImageryStatus | null>(null)
const imageryMessage = ref('本地遥感影像尚未加载。')
const imageryVisible = ref(false)
const imageryOpacity = ref(.75)
const imageryLoading = ref(false)
const surfaceVisible = ref(false)
const routeVisible = ref(true)
const startVisible = ref(true)
const endVisible = ref(true)
const featuresVisible = ref(true)
const missingFeatureHeights = ref<string[]>([])
const colorMode = ref<'slope' | 'single'>('slope')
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
  if (surfaceLoading.value) return '已匹配本地 DEM，正在加载地表。'
  return matchMessage.value
})
const overlaySelection = shallowRef<SceneLandscapeResult | null>(sceneLandscapeSelection.value)
const overlayVisible = ref(true)
const overlayOpacity = ref(.65)
const overlayMessage = ref('')
const overlayLegend = ref<Array<{ label: string; color: string }>>([])
const overlayNote = ref('')
const artifacts = ref<LandscapeArtifact[]>([])
const artifactId = ref('')
const artifactBusy = ref(false)
const artifactMessage = ref('')
let artifactRequest: globalThis.AbortController | undefined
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
let loadedSurface: DemSurface | undefined
let loadedBounds: MapBounds | undefined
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
      current.imageryLayers.addImageryProvider(provider, 0)
      current.scene.requestRender()
    }
  } catch {
    if (!disposed) error.value = '三维背景初始化失败。请检查 WebGL 与本地 Cesium 资源；可继续使用二维路线分析。'
  }
}
async function loadImagery(id = '', restore = false) {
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
      if (!item || !item.files_present) throw new Error('所选派生影像不可用')
      info = { available: true, bounds: item.bounds, image_url: item.image_url,
        source: 'Copernicus Data Space Ecosystem', scene_id: id, acquired_on: item.acquired.slice(0, 10),
        resolution_m: item.nominal_resolution_m, crs: item.crs, attribution: item.attribution,
        downloaded_on: item.sources.map(source => source.downloaded.slice(0, 10)).sort().at(-1),
        license: 'Copernicus Sentinel 数据许可' }
    } else info = await getLocalImagery()
    if (!info.available || !info.bounds || !info.image_url) throw new Error(info.message || '本地影像不可用')
    if (disposed || version !== surfaceVersion || current.isDestroyed()) return
    const opacity = preference?.opacity ?? imageryOpacity.value
    const visible = preference?.visible ?? true
    const url = localImageryUrl(info.image_url)
    const b = info.bounds
    const overlaps = loadedBounds && boundsOverlap(loadedBounds, b)
    if (loadedSurface && surfaceLayer && overlaps) {
      const layer = ensureTexturedSurface(current, loadedSurface)
      const success = await layer.replace(url, info.bounds)
      if (!success || disposed || version !== surfaceVersion || !surfaceLayer) return
      layer.setOpacity(opacity); layer.setVisible(surfaceVisible.value); layer.setImageryVisible(visible)
      if (ellipsoidImagery) { current.imageryLayers.remove(ellipsoidImagery); ellipsoidImagery = undefined }
      surfaceLayer.setVisible(false)
      imageryMessage.value = '影像贴覆在当前 DEM 网格上，透明像元和覆盖范围外保留地表底色。'
    } else {
      if (!id && loadedSurface) throw new Error('既有本机影像与当前 DEM 范围不相交。')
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
      imageryMessage.value = loadedSurface ? '影像与当前 DEM 范围不相交，影像按地理范围叠加在椭球上。' :
        '当前没有已加载的 DEM，影像按地理范围叠加在椭球上。'
    }
    activeImageryId = id
    imagery.value = info; imageryVisible.value = visible; imageryOpacity.value = opacity
    if (trackId) sceneSelections.set(trackId, { id, visible, opacity })
  } catch (cause) { if (!disposed && version === surfaceVersion) imageryMessage.value = cause instanceof Error ? cause.message : '影像加载失败。' }
  finally { if (!disposed && imageryRequest === request) imageryLoading.value = false }
}

function ensureTexturedSurface(current: Viewer, surface: DemSurface) {
  return imageryLayer ??= createTexturedDemSurfaceLayer(current, surface)
}

function removeOverlayObserver() {
  if (overlayObserver && viewer && !viewer.isDestroyed()) viewer.entities.remove(overlayObserver)
  overlayObserver = undefined
}

function clearSightGraphics() {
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
  imageryLayer?.setOverlayOpacity(overlayVisible.value ? overlayOpacity.value : 0)
  if (overlayObserver) overlayObserver.show = overlayVisible.value && surfaceVisible.value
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
    layer.setOverlay(texture.canvas, texture.bounds)
    layer.setVisible(surfaceVisible.value)
    surfaceLayer.setVisible(false)
    overlayLegend.value = texture.legend
    overlayNote.value = texture.note
    overlayMessage.value = selection.kind === 'viewshed' ? '视域已叠加到当前 DEM。' : '走廊轮廓已叠加到当前 DEM。'
    applyOverlayVisibility()
    if (selection.kind !== 'viewshed') return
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
    artifactMessage.value = artifacts.value.length ? '' : '没有已保存的视域或走廊成果。'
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
watch([overlayVisible, overlayOpacity, surfaceVisible], applyOverlayVisibility)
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
  productId.value = sceneSelections.get(trackId)?.id ?? ''
  libraryReady = fetchRouteImagery(trackId, version)
}, { immediate: true })
async function fetchRouteImagery(trackId: string, version: number) {
  try {
    const library = await sentinelRequest<Library>('/library')
    if (!disposed && libraryRequest === version) {
      products.value = library.products.filter(item => imageryMatchesRoute(item, trackId, currentTrack.route.value?.bounds))
    }
  } catch {
    if (!disposed && version === libraryRequest) imageryMessage.value = '新影像目录暂不可用，仍可尝试加载既有本机影像。'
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
  const tight = route && bounds === route.bounds && bounds.east - bounds.west > 180
    ? BoundingSphere.fromPoints(route.segments.flatMap(segment => segment.coordinates.map(([lon, lat]) => Cartesian3.fromDegrees(lon, lat))))
    : BoundingSphere.fromRectangle3D(Rectangle.fromDegrees(bounds.west, bounds.south, bounds.east, bounds.north))
  const radius = Math.max(tight.radius, 500)
  current.camera.flyToBoundingSphere(new BoundingSphere(tight.center, radius), {
    offset: new HeadingPitchRange(0, CesiumMath.toRadians(-42), Math.max(radius * 2.7, 1350)), duration,
  })
  current.scene.requestRender()
}

function resetView() {
  if (!viewer || viewer.isDestroyed()) return
  pauseFlight()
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
    ? routeModel?.reference ? '未贴地 · 椭球参考位置' : coordinate ? `DEM 贴地高程 ${coordinate[2].toFixed(1)} m` : '此处无 DEM 高程，无法显示贴地游标。'
    : ''
  if (!current || current.isDestroyed()) return
  if (!point || !coordinate) {
    if (cursorPoint) cursorPoint.show = false
    if (cursorLine) cursorLine.show = false
    current.scene.requestRender()
    return
  }
  const { lon, lat } = point
  const height = coordinate[2]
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
    current.camera.lookAt(frame.position, new HeadingPitchRange(frame.heading, -.52, 155))
    current.camera.lookAtTransform(Matrix4.IDENTITY)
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
    if (!losPanel.value?.cancel()) {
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
    else features.push({ point, coordinate: [point.lon, point.lat, match.coordinate[2]], label, labelBelow })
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
  try {
    const [product, route] = await Promise.all([
      getDemSurface(datasetId),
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
      const surface = parseDemSurface(product.grid, sourceHash)
      extendMeshBounds(bounds, surface.vertices)
      const nextSurface = createDemSurfaceLayer(current, surface)
      nextSurface.setVisible(true)
      try { if (model && route) showRoute(model, route) } catch (cause) { nextSurface.dispose(); throw cause }
      surfaceLayer = nextSurface; loadedSurface = surface
    }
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
    if (automatic) frameRouteAutomatically()
    else resetView()
    await restoreImagery()
  } catch {
    if (!disposed && version === surfaceVersion) {
      surfaceError.value = trackId ? '本地 DEM 加载失败，当前显示未贴地参考线。' : '本地 DEM 加载失败，当前显示椭球背景。'
      if (automatic) frameRouteAutomatically()
      else resetView()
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
      matchMessage.value = '当前路线无匹配的本地 DEM，已显示未贴地参考线。'
      await restoreImagery()
      return
    }
    matchMessage.value = '已找到覆盖当前路线的 DEM；正在检查已登记网格。'
    const { products } = await getCatalogProducts()
    if (disposed || version !== matchVersion) return
    const datasetId = automaticDem(result.candidates, products)
    matchMessage.value = '请选择匹配的本地 DEM，尚无可自动选用的唯一网格。'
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
  document.addEventListener('visibilitychange', pauseBackgroundFlight)
  reducedMotion.addEventListener('change', updateReducedMotion)
  void initialize()
  void getDemStatus().then(status => { if (!disposed) dem.value = status }).catch(cause => { if (!disposed) demError.value = cause instanceof Error ? cause.message : '无法读取 DEM 状态' })
})
onBeforeUnmount(() => {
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
    class="card-workbench"
    title="三维场景"
    :context="(currentRouteName || '未导入路线') + (selectedDatasetId ? ' · 本地 DEM' : ' · 椭球背景')"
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
    <WorkbenchCard
      title="地形数据"
      open
    >
      <label class="scene-buffer">
        地形缓冲距离（米；初始值 3000，可调整）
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
        <p class="scene-legend-item">
          <span
            class="scene-reference-key"
            :style="{ borderColor: REFERENCE_ROUTE_COLOR }"
            aria-hidden="true"
          />
          参考线（暂未贴地）
        </p>
        <details class="scene-config-guide">
          <summary>查看数据配置说明</summary>
          <p>在「数据来源与空间目录」中检查目录、已登记 DEM 和网格产品。请选择覆盖当前路线的本地数据。</p>
        </details>
      </template>
      <div
        v-for="candidate in candidates"
        :key="candidate.dataset_id"
        class="scene-candidate"
      >
        <details
          v-if="candidate.coverage"
          class="scene-config-guide"
        >
          <summary>{{ candidate.source }} · 查看覆盖估计</summary>
          <p>
            路线有效覆盖 {{ candidate.coverage.route_coverage_ratio === null ? '无可计算长度' : `${(candidate.coverage.route_coverage_ratio * 100).toFixed(1)}%` }}，缓冲区面积有效覆盖 {{ (candidate.coverage.aoi_coverage_ratio * 100).toFixed(1) }}%（采样估计）。
            {{ candidate.coverage_status === 'full' ? '采样点完整覆盖。' : candidate.coverage_status === 'none' ? '采样点无覆盖。' : candidate.coverage_status === 'undetermined' ? '路线覆盖无法确定。' : '采样点部分覆盖。' }}
          </p>
        </details>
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
      <details
        v-if="surfaceDetails"
        class="scene-config-guide"
      >
        <summary>查看本地 DEM 技术详情</summary>
        <p>{{ surfaceDetails }}</p>
      </details>
    </WorkbenchCard>
    <WorkbenchCard
      v-if="selectedDatasetId"
      title="地形与路线图层"
      open
    >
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
          <option value="slope">按坡度</option>
          <option value="single">单色</option>
        </select>
      </label>
      <ul
        v-if="activeTrackId && colorMode === 'slope'"
        class="scene-slope-legend"
        aria-label="GPS 坡度图例"
      >
        <li
          v-for="item in slopeLegend"
          :key="item.label"
          class="scene-legend-item"
        >
          <span
            class="scene-slope-key"
            :style="{ backgroundColor: item.color }"
            aria-hidden="true"
          />
          {{ item.label }}
        </li>
      </ul>
      <p v-if="activeTrackId">
        坡度来自 GPS 剖面（与路线分析一致），轨迹高度为 DEM 贴地。
      </p>
    </WorkbenchCard>
    <WorkbenchCard
      title="景观成果叠加"
      :open="!!overlaySelection"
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
          @click="overlaySelection = sceneLandscapeSelection; overlayVisible = true"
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
            {{ item.kind === 'viewshed' ? '视域' : '走廊' }} · {{ item.created_at }} · {{ item.status === 'ready' ? '可用' : '待核验' }}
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
        <ul
          class="scene-slope-legend"
          aria-label="景观叠加图例"
        >
          <li
            v-for="item in overlayLegend"
            :key="item.label"
            class="scene-legend-item"
          >
            <span
              class="scene-slope-key"
              :style="{ backgroundColor: item.color }"
              aria-hidden="true"
            />{{ item.label }}
          </li>
        </ul>
        <p v-if="overlaySelection?.kind === 'viewshed'">
          观察高度 {{ overlaySelection.result.parameters.observer_height_m }} m
        </p>
        <p>{{ overlayNote }}</p>
      </template>
    </WorkbenchCard>
    <WorkbenchCard
      title="本地遥感影像"
      open
    >
      <label
        v-if="products.length"
        class="scene-input"
      >已处理影像
        <select v-model="productId">
          <option value="">既有本机 Sentinel-2</option>
          <option
            v-for="item in products"
            :key="item.id"
            :value="item.id"
          >{{ item.acquired.slice(0, 10) }} · {{ item.id.slice(0, 8) }}</option>
        </select>
      </label>
      <button
        type="button"
        class="gis-primary scene-layer-action"
        :disabled="imageryLoading || surfaceLoading || !viewerReady || (!productId && !selectedDatasetId)"
        aria-describedby="scene-imagery-status"
        @click="loadImagery(productId)"
      >
        加载本地 Sentinel-2 影像
      </button>
      <p
        id="scene-imagery-status"
        class="workbench-status"
        aria-live="polite"
      >
        {{ imageryMessage }}
      </p>
      <template v-if="imagery">
        <label class="scene-check"><input
          v-model="imageryVisible"
          type="checkbox"
        >显示本地影像</label>
        <label class="scene-input">影像透明度 <input
          v-model.number="imageryOpacity"
          type="range"
          min="0"
          max="1"
          step="0.05"
        ></label>
        <p>
          {{ imagery.source }} · {{ imagery.scene_id }} · 成像 {{ imagery.acquired_on }}
          <span v-if="imagery.downloaded_on"> · 获取 {{ imagery.downloaded_on }}</span>
          · {{ imagery.resolution_m }} m · {{ imagery.crs }}<span v-if="imagery.original_crs">（源 {{ imagery.original_crs }}）</span>
          · {{ imagery.license }} · {{ imagery.attribution }}。
        </p>
      </template>
    </WorkbenchCard>
    <WorkbenchCard
      title="高程与定位"
      :open="!!selectedDatasetId"
    >
      <p>{{ losMode ? `左键通视选点 ${losMode}` : selectedDatasetId ? '左键高程查询 · 点击路线或特征点定位剖面。' : '地表高程查询需要匹配的本地 DEM。' }}</p>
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
    <SceneLineOfSight
      ref="losPanel"
      :dataset-id="selectedDatasetId"
      :source-hash="selectedSourceHash"
      @mode="losMode = $event; if ($event) pauseFlight()"
      @preview="previewSight"
      @result="showSight"
    />
    <WorkbenchCard
      v-if="viewpointInfo || viewpointMessage"
      title="场景观景点"
      open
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
    <WorkbenchCard
      title="TIN 线框"
      open
    >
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
      <p v-if="tinStats">
        TIN 是 DEM 的稀疏采样表达，三角面内部可能与全分辨率地表存在高差；线框仅在显示时抬高 2 米以减少重叠，未改变源高程。
      </p>
      <p
        v-if="tinError"
        role="alert"
        class="scene-error"
      >
        {{ tinError }}
      </p>
    </WorkbenchCard>
    <WorkbenchCard title="数据来源与空间目录">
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
        <dl
          v-if="dem.available"
          class="scene-source"
        >
          <dt>来源</dt><dd>{{ dem.source }}</dd><dt>许可</dt><dd>{{ dem.license }}</dd><dt>坐标系</dt><dd>{{ dem.crs }}</dd><dt>高程基准</dt><dd>{{ dem.vertical_datum }}</dd>
        </dl>
        <p>{{ dem.available ? '后端另行配置的分析 DEM 可用；三维地表以所选空间目录记录为准。' : '后端分析 DEM 尚未配置；可使用上方空间目录候选。' }}</p>
      </template>
      <p>背景：本地 Natural Earth II（公共领域）。仅作全球底图，非 DEM，也不代表当前遥感影像。</p>
      <DataCatalog />
    </WorkbenchCard>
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
.scene-main { display: flex; flex-direction: column; height: 100%; min-width: 0; }
.scene-viewport { flex: 1; min-height: 0; position: relative; }
.scene-viewer { height: 100%; background: #0c1722; position: relative; }
.scene-viewer :deep(.cesium-viewer),.scene-viewer :deep(.cesium-viewer-cesiumWidgetContainer),.scene-viewer :deep(.cesium-widget),.scene-viewer :deep(canvas) { width: 100%; height: 100%; }
.scene-viewer :deep(.cesium-widget-credits) { position: absolute; bottom: 0; }
.scene-map-error { position: absolute; top: 45%; inset-inline: 16px; padding: 12px; background: #f8faf6; color: #8f3127; }
.scene-error { color: #8f3127; }
.card-workbench.gis-workbench :deep(button:disabled) { color: #53645c; background: #e8ede9; border-color: #c6d0c9; opacity: 1; cursor: not-allowed; box-shadow: none; }
.scene-slope-legend { display: flex; flex-wrap: wrap; gap: 6px 14px; padding: 0; margin: 6px 0; list-style: none; font-size: 13px; }
.scene-legend-item { display: flex; align-items: center; gap: 7px; }
.scene-reference-key,.scene-slope-key { width: 20px; flex: 0 0 20px; }
.scene-reference-key { border-top: 3px dashed; }
.scene-slope-key { height: 4px; border-radius: 2px; }
.scene-config-guide { margin-block: 8px; }
.scene-config-guide summary { cursor: pointer; }
.scene-buffer { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.scene-buffer input { flex: none; }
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
