<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import 'cesium/Build/Cesium/Widgets/widgets.css'
import type { ImageryLayer, Viewer } from 'cesium'
import { getDemStatus, getTinData, getTerrainCandidates, getCatalogProducts, getDemSurface, getTerrainChunk, getDrapedTrack, queryTerrainElevation, createTerrainGrid, getLocalImagery, localImageryUrl, type DemCandidate, type DemStatus, type LocalImageryStatus } from '../api'
import { createTinLayer, parseTin, type TinData } from '../tinLayer'
import { createDemSurfaceLayer, parseDemSurface, type DemSurface } from '../demSurfaceLayer'
import { createDrapedRouteLayer } from '../drapedRouteLayer'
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
const surfaceMessage = ref('请选择当前路线的本地 DEM，加载真实地表。')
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
const selectedDatasetId = ref<string | null>(null)
const selectedSourceHash = ref<string | null>(null)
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
    const controller = current.scene.screenSpaceCameraController
    controller.enableRotate = true; controller.enableTilt = true; controller.enableZoom = true; controller.enableTranslate = true
    controller.rotateEventTypes = C.CameraEventType.LEFT_DRAG
    controller.tiltEventTypes = [C.CameraEventType.RIGHT_DRAG, C.CameraEventType.MIDDLE_DRAG, C.CameraEventType.PINCH]
    controller.zoomEventTypes = [C.CameraEventType.WHEEL, C.CameraEventType.PINCH]
    current.camera.setView({ destination: C.Cartesian3.fromDegrees(105, 30, 22000000) })
    current.scene.renderError.addEventListener(() => {
      error.value = '三维渲染失败，请检查浏览器硬件加速后重新进入本模块。二维路线分析仍可使用。'
      viewerReady.value = false
      current.useDefaultRenderLoop = false
    })
    const handler = new C.ScreenSpaceEventHandler(current.scene.canvas)
    handler.setInputAction((event: { position: import('cesium').Cartesian2 }) => {
      const datasetId = selectedDatasetId.value
      if (!datasetId || current.isDestroyed()) return
      const picked = current.scene.pickPositionSupported ? current.scene.pickPosition(event.position) : undefined
      const ray = current.camera.getPickRay(event.position)
      const point = picked || (ray ? current.scene.globe.pick(ray, current.scene) : undefined)
      if (!point) { elevationMessage.value = '此处无法定位，请点击地球表面后重试。'; return }
      const position = C.Cartographic.fromCartesian(point)
      const lon = C.Math.toDegrees(position.longitude), lat = C.Math.toDegrees(position.latitude)
      queryAt(datasetId, lon, lat)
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
  let candidate: ReturnType<typeof createTexturedDemSurfaceLayer> | undefined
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
    const overlaps = loadedBounds && loadedBounds.west < b.east && b.west < loadedBounds.east &&
      loadedBounds.south < b.north && b.south < loadedBounds.north
    if (loadedSurface && surfaceLayer && overlaps) {
      candidate = createTexturedDemSurfaceLayer(current, loadedSurface)
      const success = await candidate.replace(url, info.bounds)
      if (!success || disposed || version !== surfaceVersion || !surfaceLayer) { candidate.dispose(); return }
      candidate.setOpacity(opacity); candidate.setVisible(surfaceVisible.value); candidate.setImageryVisible(visible)
      const previous = imageryLayer
      imageryLayer = candidate; candidate = undefined
      if (ellipsoidImagery) { current.imageryLayers.remove(ellipsoidImagery); ellipsoidImagery = undefined }
      surfaceLayer.setVisible(false)
      previous?.dispose()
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
      imageryLayer?.dispose(); imageryLayer = undefined
      surfaceLayer?.setVisible(surfaceVisible.value)
      current.camera.flyTo({ destination: rectangle, duration: .6 })
      current.scene.requestRender()
      imageryMessage.value = loadedSurface ? '影像与当前 DEM 范围不相交，影像按地理范围叠加在椭球上。' :
        '当前没有已加载的 DEM，影像按地理范围叠加在椭球上。'
    }
    activeImageryId = id
    imagery.value = info; imageryVisible.value = visible; imageryOpacity.value = opacity
    if (trackId) sceneSelections.set(trackId, { id, visible, opacity })
  } catch (cause) { candidate?.dispose(); if (!disposed && version === surfaceVersion) imageryMessage.value = cause instanceof Error ? cause.message : '影像加载失败。' }
  finally { if (!disposed && imageryRequest === request) imageryLoading.value = false }
}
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
function resetView() {
  if (!viewer || viewer.isDestroyed()) return
  void import('cesium').then(C => {
    if (!disposed && viewer && !viewer.isDestroyed()) {
      const bounds = loadedBounds ?? currentTrack.route.value?.bounds
      if (!bounds) {
        viewer.camera.flyTo({ destination: C.Cartesian3.fromDegrees(105, 30, 22000000), duration: .8 })
        return
      }
      const centre = C.Cartesian3.fromDegrees((bounds.west + bounds.east) / 2, (bounds.south + bounds.north) / 2)
      const corner = C.Cartesian3.fromDegrees(bounds.east, bounds.north)
      const radius = Math.max(C.Cartesian3.distance(centre, corner), 1000)
      viewer.camera.flyToBoundingSphere(new C.BoundingSphere(centre, radius), {
        offset: new C.HeadingPitchRange(0, C.Math.toRadians(-42), Math.max(radius * 2.7, 5000)), duration: .8,
      })
    }
  })
}
async function focusRoutePoint(kind: 'highest' | 'lowest' | 'selected') {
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
function clearSurface() {
  surfaceVersion++
  queryVersion++
  imageryRequest++
  imageryLoading.value = false
  routeLayer?.dispose(); routeLayer = undefined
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
  elevationMessage.value = '点击三维场景查询已加载 DEM 的高程。'
  queryLongitude.value = ''; queryLatitude.value = ''
}
async function loadSurface(datasetId: string, automatic = false) {
  const current = viewer, trackId = currentTrack.currentTrackId.value
  if (!viewerReady.value || !current || current.isDestroyed() || !trackId || surfaceLoading.value) return
  clearSurface()
  const version = surfaceVersion
  surfaceLoading.value = true; surfaceError.value = ''; surfaceMessage.value = '正在校验并加载本地 DEM 网格…'
  try {
    const [product, route] = await Promise.all([getDemSurface(datasetId), getDrapedTrack(trackId, datasetId, bufferM.value, !automatic)])
    if (disposed || current.isDestroyed() || version !== surfaceVersion || currentTrack.currentTrackId.value !== trackId) return
    if (product.dataset_id !== datasetId || route.dataset_id !== datasetId || route.track_id !== trackId) throw new Error('地形或路线与当前选择不一致')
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
        routeLayer = createDrapedRouteLayer(current, route); chunkLayers = pending
      } catch (cause) { pending.forEach(layer => layer.dispose()); throw cause }
    } else {
      const surface = parseDemSurface(product.grid, sourceHash)
      extendMeshBounds(bounds, surface.vertices)
      const nextSurface = createDemSurfaceLayer(current, surface)
      nextSurface.setVisible(true)
      try { routeLayer = createDrapedRouteLayer(current, route) } catch (cause) { nextSurface.dispose(); throw cause }
      surfaceLayer = nextSurface; loadedSurface = surface
    }
    loadedBounds = bounds
    surfaceVisible.value = true
    imageryMessage.value = loadedSurface ? '可加载与当前网格对齐的本地 Sentinel-2 影像。' : '当前分块网格暂不支持本地影像贴合。'
    selectedDatasetId.value = datasetId; selectedSourceHash.value = sourceHash
    routeVisible.value = true; startVisible.value = true; endVisible.value = true
    surfaceMessage.value = `已加载真实 DEM：${product.product_id} · ${product.source} · ${product.license} · 原生分辨率 ${product.resolution_m ?? '未知'} m。EPSG:4326，WGS84 椭球高（米）。网格范围：经度 ${bounds.west.toFixed(4)} 至 ${bounds.east.toFixed(4)}°，纬度 ${bounds.south.toFixed(4)} 至 ${bounds.north.toFixed(4)}°。地表范围外显示椭球背景。贴地采样：${route.sampling_method}，缺失 ${route.missing_count} 点。${route.cache_message || (route.cache_hit === true ? '已命中网格产品索引；贴地路线仍重新计算。' : route.cache_hit === false ? '已登记网格产品索引；贴地路线已重新计算。' : '')}`
    resetView()
    await restoreImagery()
  } catch (cause) {
    if (!disposed && version === surfaceVersion) { surfaceError.value = cause instanceof Error ? cause.message : '真实地表加载失败。'; surfaceMessage.value = '当前未加载真实地表。' }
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
watch([activeTrackId, bufferM, viewerReady], async ([trackId, buffer, ready], _, onCleanup) => {
  const version = ++matchVersion
  clearSurface()
  surfaceError.value = ''; gridMessage.value = ''; tinError.value = ''
  surfaceMessage.value = '当前显示椭球背景。'
  candidates.value = []
  if (!trackId) {
    matchMessage.value = '导入或从空间数据目录读取路线后，可检查本地 DEM 覆盖。'
    if (ready) { resetView(); await restoreImagery() }
    return
  }
  if (!ready) { matchMessage.value = '等待三维场景初始化。'; return }
  const controller = new globalThis.AbortController()
  onCleanup(() => controller.abort())
  matchMessage.value = '正在等待本地目录并检查当前路线的 DEM 覆盖…'
  try {
    const result = await getTerrainCandidates(trackId, buffer, controller.signal)
    if (disposed || version !== matchVersion) return
    candidates.value = result.candidates
    if (!result.candidates.some(hasRouteCoverage)) {
      matchMessage.value = '当前路线无匹配的本地 DEM。可继续使用二维路线分析。'
      resetView()
      await restoreImagery()
      return
    }
    matchMessage.value = '已找到覆盖当前路线的 DEM；正在检查已登记网格。'
    const { products } = await getCatalogProducts()
    if (disposed || version !== matchVersion) return
    const datasetId = automaticDem(result.candidates, products)
    matchMessage.value = datasetId ? '已匹配当前路线和已登记的本地网格。' : '请选择匹配的本地 DEM；尚无可自动选用的唯一网格。'
    if (datasetId) await loadSurface(datasetId, true)
    else await restoreImagery()
  } catch (cause) {
    if (!disposed && version === matchVersion) matchMessage.value = cause instanceof Error ? cause.message : '无法检查本地 DEM 覆盖。'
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
  void initialize()
  void getDemStatus().then(status => { if (!disposed) dem.value = status }).catch(cause => { if (!disposed) demError.value = cause instanceof Error ? cause.message : '无法读取 DEM 状态' })
})
onBeforeUnmount(() => {
  disposed = true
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
    help="左键拖动平移观察中心，右键或中键拖动倾斜，滚轮缩放。点击地表查询本地 DEM 高程。"
  >
    <template #map>
      <div
        ref="host"
        class="scene-viewer"
        aria-label="独立 Cesium 三维地球"
      />
      <p
        v-if="error"
        class="scene-map-error"
        role="alert"
      >
        {{ error }}
      </p>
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
      <p aria-live="polite">
        {{ matchMessage }}
      </p>
      <div
        v-for="candidate in candidates"
        :key="candidate.dataset_id"
        class="scene-candidate"
      >
        <p v-if="candidate.coverage">
          {{ candidate.source }}：路线有效覆盖 {{ candidate.coverage.route_coverage_ratio === null ? '无可计算长度' : `${(candidate.coverage.route_coverage_ratio * 100).toFixed(1)}%` }}，缓冲区面积有效覆盖 {{ (candidate.coverage.aoi_coverage_ratio * 100).toFixed(1) }}%（采样估计）。
          {{ candidate.coverage_status === 'full' ? '采样点完整覆盖。' : candidate.coverage_status === 'none' ? '采样点无覆盖。' : candidate.coverage_status === 'undetermined' ? '路线覆盖无法确定。' : '采样点部分覆盖。' }}
        </p>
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
      <p
        class="workbench-status"
        aria-live="polite"
      >
        {{ surfaceMessage }}
      </p>
      <p
        v-if="surfaceError"
        role="alert"
        class="scene-error"
      >
        {{ surfaceError }}
      </p>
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
          @change="imageryLayer ? imageryLayer.setVisible(surfaceVisible) : chunkLayers.length ? chunkLayers.forEach(layer => layer.setVisible(surfaceVisible)) : surfaceLayer?.setVisible(surfaceVisible)"
        > 真实 DEM 表面</label>
        <label class="scene-check"><input
          v-model="routeVisible"
          type="checkbox"
          @change="routeLayer?.setRouteVisible(routeVisible)"
        > 贴地路线</label>
        <label class="scene-check"><input
          v-model="startVisible"
          type="checkbox"
          @change="routeLayer?.setStartVisible(startVisible)"
        > 起点</label>
        <label class="scene-check"><input
          v-model="endVisible"
          type="checkbox"
          @change="routeLayer?.setEndVisible(endVisible)"
        > 终点</label>
      </fieldset>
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
        class="gis-primary"
        :disabled="imageryLoading || surfaceLoading || !viewerReady || (!productId && !selectedDatasetId)"
        @click="loadImagery(productId)"
      >
        加载本地 Sentinel-2 影像
      </button>
      <p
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
      <div
        v-if="selectedDatasetId"
        class="workbench-actions"
      >
        <button
          v-if="selectedDatasetId"
          type="button"
          @click="focusRoutePoint('highest')"
        >
          定位路线最高点
        </button>
        <button
          v-if="selectedDatasetId"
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
      title="TIN 线框"
      open
    >
      <button
        type="button"
        :disabled="tinLoading || !selectedDatasetId"
        :aria-pressed="tinVisible"
        @click="toggleTin"
      >
        {{ tinLoading ? '正在加载 TIN…' : tinVisible ? '关闭 TIN 线框' : '显示 TIN 线框' }}
      </button>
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
.scene-viewer { height: 100%; background: #0c1722; position: relative; }
.scene-viewer :deep(.cesium-viewer),.scene-viewer :deep(.cesium-viewer-cesiumWidgetContainer),.scene-viewer :deep(.cesium-widget),.scene-viewer :deep(canvas) { width: 100%; height: 100%; }
.scene-viewer :deep(.cesium-widget-credits) { position: absolute; bottom: 0; }
.scene-map-error { position: absolute; top: 45%; inset-inline: 16px; padding: 12px; background: #f8faf6; color: #8f3127; }
.scene-error { color: #8f3127; }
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
