<script setup lang="ts">
import RasterLegend from './RasterLegend.vue'
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, useId, watch } from 'vue'
import {
  ApiError, getTerrainCandidates, getCatalogProducts, getCatalogDatasets, getLandscapeTerrain, getLandscapeLandcover, analyzeLandscapeViewshed,
  analyzeLandscapeCorridor, getLandscapeCoverPreview, saveLandscapeArtifact, type CatalogDataset, type LandscapeTerrain, type LandscapeViewshed,
  type LandscapeLandcover, type LandscapeCorridor, type LandscapeGrid, type LandscapeOperation,
} from '../api'
import { currentTrack } from '../currentTrack'
import { sharedAnalysis, verifiedResult, factorBinding, corridorBinding, isTerrainField } from '../analysisSession'
import { automaticDem } from '../sceneTerrain'
import { analysisRaster, geographicBounds, northUpGrid, viewshedObserver, type RasterField, type RasterLayer } from '../landscapeLayers'
import LandscapeMap from './LandscapeMap.vue'
import MetricHelp from './MetricHelp.vue'
import MapWorkbench from './MapWorkbench.vue'
import WorkbenchCard from './WorkbenchCard.vue'
import { sceneLandscapeSelection } from '../sceneLandscape'
import { parseQueryCoordinates } from '../terrainCoordinates'
import { bindLandscapeCalculation, calculationUsesDraft, confirmedLandscapePayload,
  landcoverIdentityChanged, landscapeSourceChanged, type LandscapeCalculation, type LandscapeDraft } from '../landscapeResult'

const tabs = [
  { id: 'layers', label: '图层' },
  { id: 'analysis', label: '分析' },
  { id: 'results', label: '成果' },
] as const
type LandscapeTab = typeof tabs[number]['id']
const activeTab = ref<LandscapeTab>('layers')
const tabsKey = useId()
function activateNext(event: globalThis.KeyboardEvent, selected: LandscapeTab) {
  const current = tabs.findIndex(tab => tab.id === selected)
  let next: number
  switch (event.key) {
    case 'ArrowLeft': next = (current + tabs.length - 1) % tabs.length; break
    case 'ArrowRight': next = (current + 1) % tabs.length; break
    case 'Home': next = 0; break
    case 'End': next = tabs.length - 1; break
    default: return
  }
  event.preventDefault()
  const id = tabs[next].id
  activeTab.value = id
  document.getElementById(tabsKey + '-' + id)?.focus()
}

const emit = defineEmits<{ scene: [] }>()

type Field = RasterField | 'worldcover' | 'corridor'
const names: Record<Field, string> = { slope_deg: '坡度', aspect_deg: '坡向', hillshade: '地形阴影', relief_m: '3×3 地形起伏度', viewshed: '视域', worldcover: 'WorldCover 土地覆盖', corridor: '路线周边统计' }
const datasets = ref<CatalogDataset[]>([])
const datasetId = ref('')
const refreshingSources = ref(false)
const catalogRefreshFailed = ref(false)
const canRetrySourceRefresh = ref(false)
const sourceRefreshMessage = ref('')
const selectedDataset = computed(() => datasets.value.find(item => item.dataset_id === datasetId.value))
function capability(kind: LandscapeOperation) {
  return selectedDataset.value?.landscape_capabilities?.[kind]
}
function canCalculate(kind: LandscapeOperation) {
  return !refreshingSources.value && !catalogRefreshFailed.value && capability(kind)?.calculation?.status === 'available'
}
function capabilityNote(kind: LandscapeOperation) {
  const value = capability(kind)
  if (!value?.calculation || !value.preview) return 'DEM 计算与预览能力未核验。'
  if (value.calculation.status !== 'available') return value.calculation.reason
  return value.preview.status === 'available' ? '' : value.preview.reason
}
const terrain = shallowRef<LandscapeTerrain | null>(null)
const viewshed = shallowRef<LandscapeViewshed | null>(null)
const corridor = ref<LandscapeCorridor | null>(null)
const cover = ref<LandscapeLandcover | null>(null)
const coverPreview = shallowRef<Awaited<ReturnType<typeof getLandscapeCoverPreview>> | null>(null)
const layerSettings = ref(Object.fromEntries(Object.keys(names).map(key => [key, { visible: true, opacity: .9 }])) as Record<Field, { visible: boolean; opacity: number }>)
const field = ref<Field>('slope_deg')
const settings = computed(() => layerSettings.value[field.value])
const raster = shallowRef<RasterLayer | null>(null)
const displayError = ref('')
const longitude = ref<string | number>('')
const latitude = ref<string | number>('')
const observerHeight = ref(1.7)
const targetHeight = ref(0)
const radius = ref(1000)
const buffer = ref(500)
const busy = ref(false)
const calculations = shallowRef<Partial<Record<LandscapeOperation, LandscapeCalculation | null>>>({})
const pendingSave = shallowRef<LandscapeCalculation | null>(null)
const invalidated = shallowRef<Partial<Record<LandscapeOperation, LandscapeCalculation | null>>>({})
const observerChoice = shallowRef<{ lon: number; lat: number; label: string } | null>(null)
const kinds = ['terrain', 'viewshed', 'corridor'] as const
const resultNames = { terrain: '地形因子', viewshed: '视域', corridor: '路线周边统计' }
let publishedSelection: typeof sceneLandscapeSelection.value = null
const message = ref('请选择已登记 DEM，计算区域地形因子。')
const coverMessage = ref('正在检查土地覆盖数据…')
const currentRoute = computed(() => currentTrack.route.value)
function currentDraft(kind: LandscapeOperation): LandscapeDraft | null {
  const dem = selectedDataset.value
  if (!dem) return null
  const draft: LandscapeDraft = { datasetId: dem.dataset_id, demSha: dem.sha256, parameters: { dataset_id: dem.dataset_id } }
  if (kind === 'viewshed') {
    const position = parseQueryCoordinates(longitude.value, latitude.value)
    if (!position || ![observerHeight.value, targetHeight.value, radius.value].every(Number.isFinite)) return null
    Object.assign(draft.parameters, { longitude: position[0], latitude: position[1], observer_height_m: observerHeight.value,
      target_height_m: targetHeight.value, radius_m: radius.value })
  } else if (kind === 'corridor') {
    const trackId = currentTrack.currentTrackId.value
    if (!trackId || !Number.isFinite(buffer.value)) return null
    Object.assign(draft.parameters, { track_id: trackId, buffer_m: buffer.value })
    draft.coverId = cover.value?.dataset_id
    draft.coverSha = cover.value?.sha256
  }
  return draft
}
function isStale(kind: LandscapeOperation) {
  const calculation = calculations.value[kind]
  return !!calculation && (invalidated.value[kind] === calculation ||
    !calculationUsesDraft(calculation.input, currentDraft(kind)))
}
function canSave(kind: LandscapeOperation) {
  return !refreshingSources.value && !catalogRefreshFailed.value && !!calculations.value[kind] && !isStale(kind)
}
const demBounds = computed(() => (canSave('terrain') ? terrain.value?.bounds_wgs84 : null) ??
  (canSave('viewshed') ? viewshed.value?.bounds_wgs84 : null) ?? null)
const observer = computed(() => field.value === 'viewshed' && canSave('viewshed') &&
  viewshed.value?.horizontal_crs === 'EPSG:4326' ? viewshedObserver(viewshed.value) : null)
const corridorGeometry = computed(() => field.value === 'corridor' && canSave('corridor') &&
  corridor.value?.corridor_crs === 'EPSG:4326' ? corridor.value.corridor_geometry : undefined)
const activeGrid = computed(() => field.value === 'viewshed' ? (canSave('viewshed') ? viewshed.value : null)
  : ['worldcover', 'corridor'].includes(field.value) || !canSave('terrain') ? null : terrain.value)
const nativeTerrainSummary = computed(() => {
  const data = terrain.value
  if (!data || data.horizontal_crs === 'EPSG:4326') return ''
  let count = 0, min = Infinity, max = -Infinity
  for (const row of data.fields.slope_deg) for (const value of row) {
    if (value === null || !Number.isFinite(value)) continue
    count++; min = Math.min(min, value); max = Math.max(max, value)
  }
  return count ? '有效坡度像元 '+count+' 个，坡度 '+min.toFixed(1)+'–'+max.toFixed(1)+'°。' : '暂无有效坡度像元。'
})
const available = computed(() => ({
  slope_deg: !!terrain.value, aspect_deg: !!terrain.value, hillshade: !!terrain.value,
  relief_m: !!terrain.value, viewshed: !!viewshed.value, worldcover: !!coverPreview.value, corridor: !!corridor.value,
}))
let disposed = false
let sourceRefreshStarted = false
let version = 0

function previewBounds(result: NonNullable<typeof coverPreview.value>) {
  const [west, south, east, north] = result.preview.bounds
  return geographicBounds(result.preview.horizontal_crs, { west, south, east, north })
}
function updateRaster() {
  const key = field.value
  try {
    let next: RasterLayer | null = null
    if (key === 'worldcover') {
      const result = coverPreview.value
      if (result) next = {
        url: `data:image/png;base64,${result.png_base64}`, bounds: previewBounds(result), categorical: true,
        legendLayout: 'worldcover',
        legend: result.dataset.classes.map(({ name, code, color }) => ({ label: name, code, color })),
        note: `${result.warning}。像元位置采用原始窗口范围；透明区域没有有效分类。分类编码：${result.dataset.classes.map(item => item.code + ' ' + item.name).join('、')}。`,
      }
    } else if (key === 'viewshed') {
      if (canSave('viewshed') && viewshed.value?.horizontal_crs === 'EPSG:4326') next = analysisRaster(viewshed.value, viewshed.value.cells, key, '')
    } else if (key !== 'corridor' && canSave('terrain') && terrain.value?.horizontal_crs === 'EPSG:4326') {
      const units = { slope_deg: '°', aspect_deg: '°', hillshade: '', relief_m: 'm' }
      next = analysisRaster(terrain.value, terrain.value.fields[key], key, units[key])
    }
    raster.value = next
    displayError.value = ''
  } catch (cause) {
    raster.value = null
    displayError.value = cause instanceof Error ? cause.message : '地图图层无法显示。'
  }
}
watch([field, terrain, viewshed, coverPreview, () => isStale('terrain'), () => isStale('viewshed')], updateRaster)
watch(datasetId, (next, prior) => {
  if (prior && next !== prior) {
    sharedAnalysis.clear()
    invalidated.value = { ...calculations.value }
  }
  version++
  pendingSave.value = null
  message.value = '数据集已更改，请重新执行分析。'
}, { flush: 'sync' })
watch(currentTrack.currentTrackId, () => {
  invalidated.value = { ...calculations.value }
  terrain.value = corridor.value = viewshed.value = null
  datasetId.value = ''
  sceneLandscapeSelection.value = null
  version++
  pendingSave.value = null
  coverPreview.value = null
  if (field.value === 'worldcover') field.value = 'slope_deg'
  message.value = '路线已更改，可重新执行路线周边统计。'
}, { flush: 'sync' })
watch(() => [isStale('terrain'), isStale('viewshed'), isStale('corridor')], () => {
  if (pendingSave.value && isStale(pendingSave.value.input.kind)) pendingSave.value = null
  if (publishedSelection && isStale(publishedSelection.kind) && sceneLandscapeSelection.value === publishedSelection) {
    sceneLandscapeSelection.value = null
    publishedSelection = null
  }
}, { flush: 'sync' })

function sourceLabel(grid: LandscapeGrid) {
  return `${grid.source} · ${grid.license} · ${grid.horizontal_crs} · ${grid.vertical_datum} · ${grid.algorithm} · ${grid.width} × ${grid.height} 像元。`
}

async function refreshSources() {
  if (disposed || refreshingSources.value) return
  sharedAnalysis.clear()
  sourceRefreshStarted = true
  refreshingSources.value = true
  canRetrySourceRefresh.value = false
  sourceRefreshMessage.value = '正在刷新本地 DEM 目录和土地覆盖元数据…'
  pendingSave.value = null
  invalidated.value = { ...calculations.value }
  coverPreview.value = null

  const [catalog, landcover] = await Promise.allSettled([getCatalogDatasets(true), getLandscapeLandcover()])
  if (disposed) return
  catalogRefreshFailed.value = catalog.status === 'rejected'
  if (catalog.status === 'fulfilled') {
    datasets.value = catalog.value.datasets
    if (datasetId.value && !selectedDataset.value) datasetId.value = ''
  }
  cover.value = landcover.status === 'fulfilled' ? landcover.value : null
  coverMessage.value = landcover.status === 'fulfilled' ? '' : '无法刷新土地覆盖元数据。'

  canRetrySourceRefresh.value = catalogRefreshFailed.value || landcover.status === 'rejected'
  if (catalogRefreshFailed.value) {
    sourceRefreshMessage.value = 'DEM 目录刷新失败，请重试刷新数据来源。'
  } else if (landcover.status === 'rejected') {
    sourceRefreshMessage.value = 'DEM 目录已刷新，土地覆盖元数据刷新失败。可重试，地形和视域可重新计算。'
  } else {
    sourceRefreshMessage.value = '数据来源已刷新，请重新计算后再保存。'
  }
  refreshingSources.value = false
}

function openSave(kind: LandscapeOperation) {
  if (canSave(kind)) pendingSave.value = calculations.value[kind] ?? null
}

async function saveResult() {
  const confirmation = pendingSave.value
  if (!confirmation || busy.value) return
  const kind = confirmation.input.kind
  const payload = confirmedLandscapePayload(confirmation, calculations.value[kind], currentDraft(kind))
  pendingSave.value = null
  if (!payload || !canSave(kind)) {
    message.value = '成果参数已变化，请重新计算后保存。'
    return
  }
  busy.value = true
  try {
    const result = await saveLandscapeArtifact(payload)
    if (!disposed) message.value = '已保存至本机空间目录。成果编号 '+result.artifact_id+'。'
  } catch (cause) {
    if (disposed) return
    message.value = cause instanceof Error ? cause.message : '成果保存失败。'
    if (cause instanceof ApiError && ['LANDSCAPE_INPUT_CHANGED', 'LANDSCAPE_SOURCE_UNVERIFIED'].includes(cause.code ?? '')) {
      await refreshSources()
    }
  }
  finally { if (!disposed) busy.value = false }
}

function demLabel() {
  const dem = selectedDataset.value
  return dem?.display_name || dem?.source_name || datasetId.value
}
function analysisContext() {
  return selectedDataset.value ? { dataset: datasetId.value, hash: selectedDataset.value.sha256, track: currentTrack.currentTrackId.value } : undefined
}
function showTerrainInScene() {
  const ctx = analysisContext()
  if (!ctx || !terrain.value || !canSave('terrain') || !isTerrainField(field.value)) return
  const entry = sharedAnalysis.bind(ctx)
  entry.terrain = terrain.value
  entry.field = field.value
  entry.showField = true
  entry.last = 'terrain'
  sceneLandscapeSelection.value = null
  emit('scene')
}
watch(field, next => {
  const ctx = analysisContext(), entry = ctx && sharedAnalysis.match(ctx)
  if (!entry) return
  if (isTerrainField(next) && canSave('terrain')) { entry.field = next; entry.last = 'terrain' }
  if (next === 'corridor' && canSave('corridor')) entry.last = 'corridor'
})
watch(buffer, metres => {
  const ctx = analysisContext(), entry = ctx && sharedAnalysis.match(ctx)
  if (entry && entry.width !== metres) {
    entry.corridor = undefined
    entry.showCorridor = false
    entry.width = metres
  }
  if (corridor.value && corridor.value.landcover_statistics.buffer_m !== metres) {
    invalidated.value = { ...invalidated.value, corridor: calculations.value.corridor }
  }
}, { flush: 'sync' })
async function loadTerrain(automatic = false) {
  const draft = currentDraft('terrain')
  if (!draft || !canCalculate('terrain') || busy.value) return
  const label = demLabel()
  const run = ++version
  busy.value = true; message.value = '正在计算本地 DEM 地形因子…'
  try {
    const ctx = analysisContext()!
    const entry = sharedAnalysis.bind(ctx)
    const reused = automatic && await verifiedResult(entry.terrain)
    if (disposed || run !== version) return
    const result = reused || await getLandscapeTerrain(draft.datasetId)
    if (disposed || run !== version) return
    if (landscapeSourceChanged(result, draft)) {
      message.value = '计算返回的来源已变更，本次结果未采用。'
      await refreshSources()
      return
    }
    if (result.horizontal_crs === 'EPSG:4326') northUpGrid(result, result.fields.slope_deg)
    factorBinding(result, ctx)
    entry.terrain = terrain.value = result
    if (!automatic) entry.showField = true
    field.value = entry.field
    calculations.value = { ...calculations.value, terrain: bindLandscapeCalculation('terrain', result.input_snapshot, draft, { demLabel: label }) }
    message.value = reused ? '已核对 DEM 指纹与参数，复用同一份地形因子。' : '地形因子已计算，当前结果仅在内存中。'
  } catch (cause) { if (!disposed && run === version) message.value = cause instanceof Error ? cause.message : '地形因子计算失败。' }
  finally { if (!disposed) busy.value = false }
}
async function calculateViewshed() {
  if (!canCalculate('viewshed') || busy.value) return
  const draft = currentDraft('viewshed')
  if (!draft) { message.value = '请输入有效观察点和视域参数。'; return }
  const position = parseQueryCoordinates(longitude.value, latitude.value)!
  const [lon, lat] = position
  const pick = observerChoice.value
  const observerLabel = pick?.lon === lon && pick.lat === lat ? pick.label : '手动输入'
  const label = demLabel()
  const request = { dataset_id: draft.datasetId, longitude: lon, latitude: lat,
    observer_height_m: observerHeight.value, target_height_m: targetHeight.value, radius_m: radius.value }
  const run = ++version
  busy.value = true; message.value = '正在计算视域；较大半径可能较慢…'
  try {
    const result = await analyzeLandscapeViewshed(request)
    if (disposed || run !== version) return
    if (landscapeSourceChanged(result, draft)) {
      message.value = '计算返回的来源已变更，本次结果未采用。'
      await refreshSources()
      return
    }
    if (result.horizontal_crs === 'EPSG:4326') northUpGrid(result, result.cells)
    calculations.value = { ...calculations.value, viewshed: bindLandscapeCalculation('viewshed', result.input_snapshot, draft,
      { demLabel: label, observerLabel }) }
    viewshed.value = result; field.value = 'viewshed'
    publishToScene('viewshed')
    message.value = '视域已计算；本次结果仅在内存中，尚未登记或保存。'
  } catch (cause) { if (!disposed && run === version) message.value = cause instanceof Error ? cause.message : '视域计算失败。' }
  finally { if (!disposed) busy.value = false }
}
async function calculateCorridor() {
  const trackId = currentTrack.currentTrackId.value
  const draft = currentDraft('corridor')
  if (!draft || !canCalculate('corridor') || !trackId || !cover.value || busy.value) return
  const label = demLabel(), routeLabel = currentRoute.value?.name, coverLabel = cover.value.source
  const bufferM = buffer.value
  const run = ++version
  busy.value = true; message.value = '正在计算路线周边的分类面积与坡度交叉分布…'
  try {
    const result = await analyzeLandscapeCorridor(draft.datasetId, trackId, bufferM)
    if (disposed || run !== version) return
    if (landscapeSourceChanged(result, draft)) {
      message.value = '计算返回的来源已变更，本次结果未采用。'
      await refreshSources()
      return
    }
    calculations.value = { ...calculations.value, corridor: bindLandscapeCalculation('corridor', result.input_snapshot, draft,
      { demLabel: label, routeLabel, coverLabel }) }
    if (buffer.value !== bufferM) { message.value = '缓冲宽度已更改，请重新计算。'; return }
    const ctx = analysisContext()!
    corridorBinding(result, ctx, bufferM)
    corridor.value = result; field.value = 'corridor'
    publishToScene('corridor')
    message.value = '路线周边统计已计算；本次结果仅在内存中，尚未登记或保存。'
  } catch (cause) { if (!disposed && run === version) message.value = cause instanceof Error ? cause.message : '路线周边统计失败。' }
  finally { if (!disposed) busy.value = false }
}
async function loadCoverPreview() {
  const trackId = currentTrack.currentTrackId.value
  if (!trackId || !cover.value || busy.value || refreshingSources.value) return
  const coverAtRequest = cover.value
  const run = ++version
  busy.value = true; message.value = '正在读取路线附近的土地覆盖预览…'
  try {
    const result = await getLandscapeCoverPreview(trackId)
    if (disposed || run !== version) return
    if (landcoverIdentityChanged(coverAtRequest, result.dataset)) {
      message.value = '土地覆盖来源已变更，本次预览未采用。'
      await refreshSources()
      return
    }
    if (!/^[A-Za-z0-9+/=]+$/.test(result.png_base64)) throw new Error('土地覆盖预览格式无效。')
    previewBounds(result)
    coverPreview.value = result; field.value = 'worldcover'
    message.value = '已读取土地覆盖预览；透明区域没有有效分类。'
  } catch (cause) { if (!disposed && run === version) message.value = cause instanceof Error ? cause.message : '土地覆盖预览失败。' }
  finally { if (!disposed) busy.value = false }
}
function useHighest() {
  const point = currentRoute.value?.analysis.highest_point
  if (!point) { message.value = '当前路线没有可用的 GPS 高程最高点。'; return }
  observerChoice.value = { lon: point.lon, lat: point.lat, label: '路线 GPS 最高点（'+(currentRoute.value?.name ?? '当前路线')+'）' }
  longitude.value = String(point.lon); latitude.value = String(point.lat)
  message.value = '已填入 GPS 高程最高点位置；视域高度仍来自所选 DEM。'
}

function publishToScene(kind: 'viewshed' | 'corridor') {
  if (!canSave(kind)) return false
  if (kind === 'viewshed' && viewshed.value?.horizontal_crs === 'EPSG:4326') publishedSelection = { kind, result: viewshed.value }
  else if (kind === 'corridor' && corridor.value?.corridor_crs === 'EPSG:4326') {
    // A live corridor must pass /validate-input on scene entry. Never also
    // publish it in the independent saved-overlay slot before verification.
    const ctx = analysisContext()
    if (!ctx) return false
    const entry = sharedAnalysis.bind(ctx)
    entry.width = buffer.value
    entry.corridor = corridor.value
    entry.last = 'corridor'
    entry.showCorridor = true
    publishedSelection = null
  } else return false
  sceneLandscapeSelection.value = publishedSelection
  return true
}
function viewInScene(kind: 'viewshed' | 'corridor') {
  if (publishToScene(kind)) emit('scene')
}
let initialized = false
let chooseToken = 0
async function proposeDem() {
  if (!initialized || disposed || currentTrack.loading.value || datasetId.value || busy.value) return
  const token = ++chooseToken
  const track = currentTrack.currentTrackId.value
  const prior = sharedAnalysis.find(track)
  let proposed: string | null = null
  const obsolete = () => disposed || chooseToken !== token || track !== currentTrack.currentTrackId.value
  try {
    if (track) {
      message.value = '正在核验当前路线的 DEM 覆盖…'
      const { candidates } = await getTerrainCandidates(track)
      if (obsolete() || datasetId.value) return
      const all = candidates.filter(c => c.coverage?.route_coverage_ratio === 1)
      const previous = prior && all.find(c => c.dataset_id === prior.dataset)
      if (previous) proposed = previous.dataset_id
      else if (all.length === 1) proposed = all[0].dataset_id
      else if (all.length) proposed = automaticDem(all, (await getCatalogProducts()).products)
      else {
        message.value = '本地 DEM 未完整覆盖当前路线。请在分析面板核对覆盖区域。'
        return
      }
    } else if (datasets.value.length === 1 && !currentTrack.sessionNotice.value) proposed = datasets.value[0].dataset_id
    if (obsolete() || datasetId.value) return
    if (!proposed || !datasets.value.some(item => item.dataset_id === proposed)) {
      message.value = '没有唯一匹配的 DEM，请在分析面板选择。'
      return
    }
    datasetId.value = proposed
    const ctx = analysisContext()!
    const entry = sharedAnalysis.match(ctx)
    const last = entry?.last
    if (entry) buffer.value = entry.width
    await loadTerrain(true)
    if (obsolete() || datasetId.value !== proposed || !entry?.corridor || !cover.value) return
    const cached = await verifiedResult(entry.corridor)
    if (!cached || obsolete() || datasetId.value !== proposed || buffer.value !== cached.landcover_statistics.buffer_m) return
    const draft = currentDraft('corridor')
    if (!draft || landscapeSourceChanged(cached, draft)) return
    calculations.value = { ...calculations.value, corridor: corridorBinding(cached, ctx, buffer.value) }
    corridor.value = cached
    if (last === 'corridor') { field.value = 'corridor'; message.value = '已核验并复用三维路线周边统计。' }
  } catch (cause) {
    if (!obsolete()) message.value = cause instanceof Error ? cause.message : '无法自动匹配 DEM，请在分析面板核对。'
  }
}
watch([currentTrack.loading, currentTrack.currentTrackId], () => void proposeDem())
onMounted(async () => {
  sceneLandscapeSelection.value = null
  const [catalog, metadata] = await Promise.allSettled([getCatalogDatasets(true), getLandscapeLandcover()])
  if (disposed || sourceRefreshStarted) return
  if (metadata.status === 'fulfilled') { cover.value = metadata.value; coverMessage.value = '' }
  else coverMessage.value = '土地覆盖数据不可用。'
  if (catalog.status === 'rejected') { message.value = '无法读取 DEM 目录。'; return }
  datasets.value = catalog.value.datasets
  initialized = true
  await proposeDem()
})
onBeforeUnmount(() => { disposed = true; version++ })
</script>

<template>
  <MapWorkbench
    class="card-workbench landscape-workbench"
    single-panel-toggle
    title="景观分析"
    :context="(currentRoute?.name || '尚未导入 GPX') + ' · ' + names[field]"
    panel-title="图层与空间分析"
    help="地图北向上。拖动或用方向键平移，使用地图下方工具缩放或定位。结果适用于本地探索分析。"
  >
    <template #sidebar-header>
      <div
        class="landscape-tabs"
        role="tablist"
        aria-label="景观工具"
      >
        <button
          v-for="tab in tabs"
          :id="tabsKey + '-' + tab.id"
          :key="tab.id"
          type="button"
          role="tab"
          :aria-selected="activeTab === tab.id"
          :aria-controls="tabsKey + '-' + tab.id + '-pane'"
          :tabindex="activeTab === tab.id ? 0 : -1"
          @click="activeTab = tab.id"
          @keydown="activateNext($event, tab.id)"
        >
          {{ tab.label }}
        </button>
      </div>
    </template>
    <template #map>
      <LandscapeMap
        :route="currentRoute"
        :dem-bounds="demBounds"
        :raster="raster"
        :corridor="corridorGeometry"
        :observer="observer"
        :visible="settings.visible"
        :opacity="settings.opacity"
        :layer-name="field"
      >
        <template #legend>
          <RasterLegend
            v-if="raster?.legend.length && settings.visible && settings.opacity > 0"
            :layer="raster"
            :title="names[field]"
          />
        </template>
      </LandscapeMap>
    </template>
    <section
      v-show="activeTab === 'layers'"
      :id="tabsKey + '-layers-pane'"
      role="tabpanel"
      :aria-labelledby="tabsKey + '-layers'"
    >
      <WorkbenchCard
        title="图层显示"
        open
      >
        <div class="layer-controls">
          <label class="layer-select">图层
            <select v-model="field">
              <option
                v-for="(name, key) in names"
                :key="key"
                :value="key"
                :disabled="!available[key] && key !== field"
              >{{ name }}{{ available[key] ? '' : '（待计算或读取）' }}</option>
            </select>
          </label>
          <label class="layer-toggle"><input
            v-model="settings.visible"
            type="checkbox"
            :disabled="!available[field]"
          >显示当前图层</label>
          <label>图层不透明度 {{ Math.round(settings.opacity * 100) }}%
            <input
              v-model.number="settings.opacity"
              type="range"
              min="0"
              max="1"
              step="0.05"
              :disabled="!available[field]"
            >
          </label>
        </div>
        <p
          aria-live="polite"
          class="workbench-status"
        >
          {{ message }}
        </p>
        <button
          v-if="canSave('terrain') && isTerrainField(field) && currentRoute && terrain?.horizontal_crs === 'EPSG:4326'"
          type="button"
          @click="showTerrainInScene"
        >
          在三维中查看当前因子
        </button>
        <p
          v-if="sourceRefreshMessage"
          class="workbench-status"
          role="status"
        >
          {{ sourceRefreshMessage }}
        </p>
        <button
          v-if="canRetrySourceRefresh"
          type="button"
          :disabled="busy || refreshingSources"
          @click="refreshSources"
        >
          重试刷新数据来源
        </button>
        <p
          v-if="displayError"
          role="alert"
          class="landscape-error"
        >
          {{ displayError }}
        </p>
      </WorkbenchCard>
      <WorkbenchCard
        v-if="raster || (field === 'corridor' && corridor)"
        title="图层说明"
        static-section
      >
        <template #help>
          <MetricHelp
            v-if="raster"
            label="图层来源与口径"
            :explanation="raster.note || '颜色和单位见地图图例。'"
            :calculation="activeGrid ? sourceLabel(activeGrid) : field === 'worldcover' && cover ? [cover.source, cover.year, cover.license, cover.crs, cover.nominal_resolution_m + ' m'].join(' · ') : undefined"
          />
        </template>
        <p v-if="observer && raster">
          请求半径 {{ observer.radius }} m，虚线为近似范围。
        </p>
        <p v-if="field === 'corridor' && corridor">
          {{ corridorGeometry ? `蓝色边界为参与统计的 ${corridor.landcover_statistics.buffer_m} m 缓冲区。交叉统计列于下方表格。` : '统计结果，尚无可渲染空间图层。' }}
        </p>
      </WorkbenchCard>
    </section>
    <section
      v-show="activeTab === 'analysis'"
      :id="tabsKey + '-analysis-pane'"
      role="tabpanel"
      :aria-labelledby="tabsKey + '-analysis'"
    >
      <p
        class="landscape-analysis-status"
        role="status"
      >
        {{ message }}
      </p>
      <WorkbenchCard
        title="地形数据"
        open
      >
        <label>地形数据 <select v-model="datasetId">
          <option value="">请选择本地 DEM</option>
          <option
            v-for="item in datasets"
            :key="item.dataset_id"
            :value="item.dataset_id"
          >{{ item.display_name || item.source_name }} · {{ item.horizontal_crs }} · {{ item.resolution_m ?? '未知' }} m</option>
        </select></label>
        <p v-if="!datasets.length">
          当前本地目录没有可选 DEM，请先登记数据。
        </p>
        <p
          v-if="datasetId && capabilityNote('terrain')"
          role="status"
        >
          {{ capabilityNote('terrain') }}
        </p>
        <button
          type="button"
          class="gis-primary"
          :disabled="!canCalculate('terrain') || busy"
          @click="loadTerrain()"
        >
          计算地形因子
        </button>
        <div
          v-if="terrain"
          class="landscape-help-line"
        >
          <p>{{ terrain.source }} · {{ terrain.horizontal_crs }}</p>
          <MetricHelp
            label="地形因子来源与口径"
            :explanation="[terrain.license, terrain.vertical_datum, nativeTerrainSummary].filter(Boolean).join('；')"
            :calculation="[terrain.algorithm, terrain.nodata_rule, '起伏度使用 3×3 像元窗口。'].join('；')"
          />
        </div>
        <p
          v-if="terrain && isStale('terrain')"
          role="status"
        >
          参数已修改，地形因子为上次结果，地图预览已撤下。
        </p>
      </WorkbenchCard>
      <WorkbenchCard
        title="土地覆盖"
        open
      >
        <p v-if="cover">
          土地覆盖：{{ cover.source }}（{{ cover.year }}）· {{ cover.license }} · {{ cover.nominal_resolution_m }} m · {{ cover.crs }}。{{ cover.note }}
        </p>
        <p v-else>
          {{ coverMessage }}
        </p>
        <p v-if="cover">
          {{ cover.attribution }}
        </p>
        <button
          type="button"
          :disabled="!currentRoute || !cover || busy || refreshingSources"
          @click="loadCoverPreview"
        >
          显示路线附近土地覆盖
        </button>
      </WorkbenchCard>
      <WorkbenchCard
        title="视域"
        open
      >
        <div class="landscape-help-line">
          <p>仅为地形估算，不用于安全判断。</p>
          <MetricHelp
            label="视域"
            explanation="观察点近似到像元中心，未计入树木、建筑、曲率和大气。"
          />
        </div>
        <p
          v-if="datasetId && capabilityNote('viewshed')"
          role="status"
        >
          {{ capabilityNote('viewshed') }}
        </p>
        <div class="controls">
          <label>经度（°）<input
            v-model="longitude"
            type="number"
            min="-180"
            max="180"
            step="any"
          ></label>
          <label>纬度（°）<input
            v-model="latitude"
            type="number"
            min="-90"
            max="90"
            step="any"
          ></label>
          <label>观察者高度（m）<input
            v-model.number="observerHeight"
            type="number"
            min="0"
            max="100"
            step="0.1"
          ></label>
          <label>目标高度（m）<input
            v-model.number="targetHeight"
            type="number"
            min="0"
            max="100"
            step="0.1"
          ></label>
          <label>半径（m，上限 5000）<input
            v-model.number="radius"
            type="number"
            min="1"
            max="5000"
            step="100"
          ></label>
        </div>
        <div class="workbench-actions">
          <button
            type="button"
            :disabled="!currentRoute || busy"
            @click="useHighest"
          >
            采用路线 GPS 最高点位置
          </button>
          <button
            type="button"
            class="gis-primary"
            :disabled="!canCalculate('viewshed') || busy"
            @click="calculateViewshed"
          >
            计算视域
          </button>
        </div>
        <p v-if="viewshed">
          可视 {{ (viewshed.area_m2.visible_m2 / 1e6).toFixed(3) }} km² · 不可视 {{ (viewshed.area_m2.hidden_m2 / 1e6).toFixed(3) }} km² · 未知 {{ (viewshed.area_m2.unknown_m2 / 1e6).toFixed(3) }} km²。{{ viewshed.limitations }}
        </p>
        <p
          v-if="viewshed && isStale('viewshed')"
          role="status"
        >
          参数已修改，当前显示的是上次的视域结果。
        </p>
        <button
          v-if="viewshed?.horizontal_crs === 'EPSG:4326' && canSave('viewshed')"
          type="button"
          @click="viewInScene('viewshed')"
        >
          在三维中查看视域
        </button>
      </WorkbenchCard>
      <WorkbenchCard
        title="路线周边统计"
        open
      >
        <svg
          viewBox="0 0 280 66"
          role="img"
          aria-label="蓝色路线两侧淡绿区域为统计缓冲区"
        >
          <path
            d="M24 40L89 20L190 44L254 22"
            stroke="#c9e6d4"
            stroke-width="34"
            fill="none"
            stroke-linejoin="round"
            stroke-linecap="round"
          />
          <path
            d="M24 40L89 20L190 44L254 22"
            stroke="#21588c"
            stroke-width="3"
            fill="none"
          />
        </svg>
        <p>沿路线两侧各 {{ buffer }} 米绘制缓冲区，统计区内有效分类面积与坡度交叉分布。覆盖率反映有效分类面积占比，与可视范围、是否可通行或安全无关。</p>
        <p>当前路线：{{ currentRoute?.name || '尚未导入 GPX' }}；仅使用当前本地数据，不上传路线。</p>
        <p v-if="datasetId && capabilityNote('corridor')">
          {{ capabilityNote('corridor') }}
        </p>
        <p v-if="!cover">
          路线周边统计需要可用的本地 WorldCover。
        </p>
        <label>单侧缓冲距离
          <select v-model.number="buffer">
            <option
              v-if="![100,250,500,1000].includes(buffer)"
              :value="buffer"
            >{{ buffer }} m · 自定义</option>
            <option
              v-for="metres in [100,250,500,1000]"
              :key="metres"
              :value="metres"
            >{{ metres }} m</option>
          </select>
        </label>
        <button
          type="button"
          class="gis-primary"
          :disabled="!canCalculate('corridor') || !currentRoute || !cover || busy"
          @click="calculateCorridor"
        >
          计算路线周边统计
        </button>
      </WorkbenchCard>
    </section>
    <section
      v-show="activeTab === 'results'"
      :id="tabsKey + '-results-pane'"
      role="tabpanel"
      :aria-labelledby="tabsKey + '-results'"
    >
      <p
        class="landscape-analysis-status"
        role="status"
      >
        {{ message }}
      </p>
      <WorkbenchCard
        v-if="corridor"
        title="路线周边统计"
        open
      >
        <p>{{ corridor.warning }}</p>
        <p
          v-if="isStale('corridor')"
          role="status"
        >
          参数已修改，当前显示的是上次的路线周边统计结果。
        </p>
        <button
          v-if="canSave('corridor') && corridor.corridor_crs === 'EPSG:4326'"
          type="button"
          @click="viewInScene('corridor')"
        >
          在三维中查看路线周边统计
        </button>
        <template v-if="corridor.landcover_statistics.available">
          <p>有效覆盖约 {{ corridor.landcover_statistics.coverage_pct.toFixed(1) }}%；有效面积 {{ (corridor.landcover_statistics.valid_area_m2 / 1e6).toFixed(3) }} km²；NoData {{ (corridor.landcover_statistics.nodata_area_m2 / 1e6).toFixed(3) }} km²；范围外 {{ (corridor.landcover_statistics.outside_area_m2 / 1e6).toFixed(3) }} km²。</p>
          <table>
            <caption>土地覆盖面积估计</caption><thead><tr><th>类别</th><th>面积 km²</th><th>有效面积占比</th></tr></thead><tbody>
              <tr
                v-for="item in corridor.landcover_statistics.classes"
                :key="item.code"
              >
                <td>
                  <span
                    class="swatch"
                    :style="{ background: item.color }"
                  />{{ item.name }}
                </td><td>{{ (item.area_m2 / 1e6).toFixed(3) }}</td><td>{{ item.pct_of_valid.toFixed(1) }}%</td>
              </tr>
            </tbody>
          </table>
        </template>
        <p v-else>
          当前土地覆盖数据没有覆盖路线周边。
        </p>
        <p>{{ corridor.slope_landcover.warning || (corridor.slope_landcover.available ? '' : '所选 DEM 未覆盖当前路线周边。') }}</p>
        <table v-if="corridor.slope_landcover.available">
          <caption>DEM 范围内坡度 × 土地覆盖</caption><thead><tr><th>坡度</th><th>类别</th><th>面积 km²</th></tr></thead><tbody>
            <tr
              v-for="item in corridor.slope_landcover.classes"
              :key="`${item.slope_class}-${item.cover_code}`"
            >
              <td>{{ item.slope_class }}</td><td>{{ item.cover_name }}</td><td>{{ (item.area_m2 / 1e6).toFixed(3) }}</td>
            </tr>
          </tbody>
        </table>
      </WorkbenchCard>
      <WorkbenchCard
        title="成果保存"
        open
      >
        <p>结果基于下列计算输入。参数变更后须重新计算，再确认保存。</p>
        <template
          v-for="kind in kinds"
          :key="kind"
        >
          <div v-if="calculations[kind]">
            <p>
              {{ resultNames[kind] }} · {{ calculations[kind]!.demLabel }}（{{ calculations[kind]!.input.dataset_id }}）
              · {{ calculations[kind]!.finishedAt }}
            </p>
            <p v-if="kind === 'viewshed'">
              观察点 {{ calculations[kind]!.observerLabel }}（{{ calculations[kind]!.input.parameters.longitude }}, {{ calculations[kind]!.input.parameters.latitude }}）
              · 观察高度 {{ calculations[kind]!.input.parameters.observer_height_m }} m
              · 目标高度 {{ calculations[kind]!.input.parameters.target_height_m }} m
              · 半径 {{ calculations[kind]!.input.parameters.radius_m }} m
            </p>
            <p v-if="kind === 'corridor'">
              路线 {{ calculations[kind]!.routeLabel }}（{{ calculations[kind]!.input.parameters.track_id }}）
              · 缓冲 {{ calculations[kind]!.input.parameters.buffer_m }} m
              · {{ calculations[kind]!.coverLabel }}（{{ calculations[kind]!.input.landcover_id }}）
            </p>
            <p
              v-if="isStale(kind)"
              role="status"
            >
              参数或来源已变更，当前保留的是上次结果。
            </p>
            <button
              type="button"
              :disabled="busy || !canSave(kind)"
              @click="openSave(kind)"
            >
              保存{{ resultNames[kind] }}到本机
            </button>
          </div>
        </template>
        <p v-if="(terrain && !calculations.terrain) || (viewshed && !calculations.viewshed) || (corridor && !calculations.corridor)">
          部分结果缺少可信输入记录，暂不可保存。
        </p>
        <div
          v-if="pendingSave"
          role="group"
          aria-label="确认保存"
        >
          <p>将保存 {{ resultNames[pendingSave.input.kind] }} · {{ pendingSave.demLabel }} · {{ pendingSave.finishedAt }}。</p>
          <div class="workbench-actions">
            <button
              type="button"
              class="gis-primary"
              :disabled="busy"
              @click="saveResult"
            >
              确认保存成果
            </button>
            <button
              type="button"
              @click="pendingSave = null"
            >
              取消
            </button>
          </div>
        </div>
      </WorkbenchCard>
    </section>
  </MapWorkbench>
</template>

<style scoped>
.landscape-workbench :deep(.gis-sidebar-head) { display: grid; grid-template-columns: minmax(0, 1fr); gap: 6px; }
.landscape-tabs { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 4px; }
.landscape-tabs button { min-height: 36px; padding: 4px; font-weight: 650; }
.landscape-tabs button[aria-selected="true"] { border-color: var(--gis-green); color: var(--gis-green); background: var(--gis-map-paper); box-shadow: inset 0 -2px var(--gis-green); }
.landscape-analysis-status { margin: 8px 12px; font-size: 13px; }
.landscape-help-line { display: flex; align-items: center; gap: 4px; }

.controls, .layer-controls {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 10px;
}
.layer-select { grid-column: 1 / -1; }
label { display: grid; gap: 4px; margin-block: 6px; min-width: 0; }
.layer-toggle { display: flex; align-items: center; gap: 6px; }
select, input:not([type=checkbox],[type=range]) {
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--gis-line);
  border-radius: 7px;
  background: #fff;
  color: var(--gis-ink);
}
input[type=checkbox], input[type=range] { accent-color: var(--gis-green); }
input[type=range] { width: 100%; margin-inline: 0; }
.cover-legend { display: flex; flex-wrap: wrap; gap: 6px 14px; list-style: none; padding: 0; }
.cover-legend li { display: flex; align-items: center; }
.swatch { display: inline-block; flex: none; width: 11px; height: 11px; margin-right: 6px; border-radius: 2px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
caption { text-align: left; padding-block: 6px; font-weight: 650; }
th,td { text-align: left; border-bottom: 1px solid var(--line); padding: 5px 5px 5px 0; }
th:last-child,td:last-child { text-align: right; padding-right: 0; }
.landscape-error { color: #8f3127; }

</style>
