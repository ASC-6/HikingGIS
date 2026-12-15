<script setup lang="ts">
import { nextTick, computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { inspectGeoTiff, getLocalImagery, importLocalGeoTiff, localImageryUrl, sentinelRequest } from '../api'
import { currentTrack } from '../currentTrack'
import type { RasterLayer } from '../landscapeLayers'
import {
  recommendImagery, activeJobs, authLabels, formatBytes, imageryAvailabilityLabels, imageryIsReady, imageryMatchesRoute, jobLabels, publicAOIId, wugongshanAOIId,
  type AOI, type DisplayProduct, type Footprint, type DownloadPlan, type ImageryJob, type Library,
  type Overlay, type Product, type Search, type SearchPlan, type SentinelStatus,
} from '../sentinel'
import LandscapeMap from './LandscapeMap.vue'
import MetricHelp from './MetricHelp.vue'
import MapWorkbench from './MapWorkbench.vue'
import EarthSearchPanel from './EarthSearchPanel.vue'

const emit = defineEmits<{ import: []; scene: [id: string] }>()
const route = currentTrack.route
const trackId = computed(() => route.value ? currentTrack.currentTrackId.value : null)
const scope = ref<'wugongshan' | 'public' | 'route'>('route')
const isWugongshan = computed(() => scope.value === 'wugongshan')
const searchTrackId = computed(() => isWugongshan.value ? wugongshanAOIId : scope.value === 'public' ? publicAOIId : trackId.value)
const buffer = ref(1000)
const area = ref<AOI | null>(null)
const start = ref('2026-10-08')
const end = ref('2026-10-12')
const maxCloud = ref(20)
const minCoverage = ref(99.9)
const includePreview = ref(false)
const queryPlan = ref<SearchPlan | null>(null)
const authorized = ref(false)
const authTesting = ref(false)
const authError = ref('')
const plan = ref<DownloadPlan | null>(null)
const downloadConfirmed = ref(false)
const found = ref<Search | null>(null)
const selected = ref<string[]>([])
const inspected = ref<Product | null>(null)
const previewUrl = ref('')
const previewError = ref('')
const order = ref('coverage')
const page = ref(0)
const status = ref<SentinelStatus | null>(null)
const jobs = ref<ImageryJob[]>([])
const library = ref<Library>({ products: [], originals: [] })
const libraryError = ref('')
const libraryLoading = ref(false)
let libraryRevision = 0
let catalogPreviewId: string | null = null
const jobError = ref('')
const queryError = ref('')
const loading = ref('')
const submitting = ref(false)
const coverage = ref<{ geometry: Footprint; coverage_pct: number } | null>(null)
const raster = ref<RasterLayer | null>(null)
const mask = ref(true)
const relatedOnly = ref(false)
const libraryDate = ref('')
const localTiff = ref<globalThis.HTMLInputElement | null>(null)
const localMetadata = ref<globalThis.HTMLInputElement | null>(null)
const localImporting = ref(false)
const localImportMessage = ref('')
const localImportError = ref('')
const resultsPanel = ref<globalThis.HTMLDetailsElement | null>(null)
let timer: ReturnType<typeof globalThis.setInterval> | undefined
let disposed = false
let revision = 0
let refreshing = false
let receivedJobs = false

const sorted = computed(() => [...(found.value?.products ?? [])].sort((a, b) => {
  if (order.value === 'date') return b.acquired.localeCompare(a.acquired)
  if (order.value === 'cloud') return (a.cloud_pct ?? 101) - (b.cloud_pct ?? 101)
  return b.coverage_pct - a.coverage_pct || b.acquired.localeCompare(a.acquired)
}))
const visibleResults = computed(() => sorted.value.slice(page.value * 10, page.value * 10 + 10))
const selectedProducts = computed(() => sorted.value.filter(p => selected.value.includes(p.id)))
const total = computed(() => selectedProducts.value.length && selectedProducts.value.every(p => p.size_bytes !== null)
  ? selectedProducts.value.reduce((sum, p) => sum + (p.size_bytes ?? 0), 0) : null)
const visibleLibrary = computed(() => library.value.products.filter(item =>
  (!relatedOnly.value || (item.kind === 'local_geotiff' ? imageryMatchesRoute(item, trackId.value, route.value?.bounds) : item.track_id === trackId.value)) &&
  (!libraryDate.value || item.acquired.startsWith(libraryDate.value)),
))
const originals = computed(() => new Set(library.value.originals.filter(item => item.file_present).map(item => item.product.id)))
const pendingProducts = computed(() => plan.value?.products.filter(item => !item.present) ?? [])
const downloadBudget = computed(() => plan.value?.peak_required_bytes)
const downloadReady = computed(() => plan.value && pendingProducts.value.length <= 1 &&
  (!isWugongshan.value || (selected.value.length === 1 && !!plan.value.plan_id && selectedProducts.value[0]?.online === true)) &&
  (pendingProducts.value.length === 0 || status.value?.download_configured) &&
  !plan.value.products.some(item => item.occupied || item.over_limit) &&
  !selectedProducts.value.some(item => item.online === false && pendingProducts.value.some(row => row.id === item.id)) &&
  plan.value.storage_free_bytes >= plan.value.storage_reserve_bytes + (downloadBudget.value ?? 0))
const overlays = computed<Overlay[]>(() => {
  const layers: Overlay[] = []
  if (area.value) layers.push({ id: 'aoi', geometry: area.value.geometry, color: '#286b59' })
  const footprints = new Map([...visibleResults.value, ...selectedProducts.value].map(p => [p.id, p]))
  for (const p of footprints.values()) {
    layers.push({ id: p.id, geometry: p.footprint, color: '#94610b', highlighted: p.id === inspected.value?.id || selected.value.includes(p.id) })
  }
  if (coverage.value) layers.push({ id: 'union', geometry: coverage.value.geometry, color: '#295c9b' })
  return layers
})

function describe(error: unknown) { return error instanceof Error ? error.message : '请求失败，请重试。' }
function clearResults() {
  found.value = null; inspected.value = null; selected.value = []; coverage.value = null
  plan.value = null; downloadConfirmed.value = false
  previewUrl.value = ''; previewError.value = ''; page.value = 0
}
watch([searchTrackId, buffer], () => {
  revision++; loading.value = ''; area.value = null; authorized.value = false; queryError.value = ''
  queryPlan.value = null; raster.value = null; catalogPreviewId = null; clearResults()
})
watch([start, end, maxCloud, minCoverage, includePreview], () => {
  authorized.value = false; queryPlan.value = null
  revision++; loading.value = ''; clearResults()
})
watch(scope, next => {
  const wugongshan = next === 'wugongshan'
  start.value = wugongshan ? '2026-10-08' : new Date(Date.now() - 89 * 86400000).toISOString().slice(0, 10)
  end.value = wugongshan ? '2026-10-12' : new Date().toISOString().slice(0, 10)
  maxCloud.value = wugongshan ? 20 : 30
  minCoverage.value = wugongshan ? 99.9 : 80
  includePreview.value = false
}, { immediate: true })
watch(order, () => { page.value = 0 })
watch(selected, async (ids) => {
  const id = found.value?.search_id
  coverage.value = null
  plan.value = null; downloadConfirmed.value = false
  if (!ids.length || !id) return
  try {
    const selection = { search_id: id, ids }
    const result = await Promise.all([
      sentinelRequest<{ geometry: Footprint; coverage_pct: number }>('/coverage', selection),
      sentinelRequest<DownloadPlan>('/download-plan', selection),
    ])
    if (selected.value === ids && found.value?.search_id === id) {
      coverage.value = result[0]
      plan.value = result[1]
    }
  } catch (error) {
    if (selected.value === ids && found.value?.search_id === id) queryError.value = describe(error)
  }
})
async function generate() {
  if (!searchTrackId.value || loading.value) return
  const job = ++revision
  loading.value = '正在本机生成检索 AOI…'; queryError.value = ''; authorized.value = false; clearResults()
  queryPlan.value = null
  try {
    const data = await sentinelRequest<AOI>('/aoi', { track_id: searchTrackId.value, buffer_m: buffer.value })
    if (revision === job) area.value = data
  } catch (error) { if (revision === job) queryError.value = describe(error) }
  finally { if (revision === job) loading.value = '' }
}
function queryParameters() {
  return { track_id: searchTrackId.value, buffer_m: buffer.value, aoi_id: area.value?.aoi_id,
    start: start.value, end: end.value, max_cloud: maxCloud.value, min_coverage: minCoverage.value,
    include_preview: includePreview.value }
}
async function reviewQuery() {
  if (!area.value || !isWugongshan.value || loading.value) return
  const job = ++revision
  loading.value = '正在本机核对待发参数…'; queryError.value = ''; authorized.value = false
  try {
    const result = await sentinelRequest<SearchPlan>('/search-plan', queryParameters())
    if (revision === job) queryPlan.value = result
  } catch (error) { if (revision === job) queryError.value = describe(error) }
  finally { if (revision === job) loading.value = '' }
}
async function discover() {
  if (!searchTrackId.value || !area.value || !authorized.value || loading.value || (isWugongshan.value && !queryPlan.value)) return
  const job = ++revision
  loading.value = '正在检索 Copernicus 目录…'; queryError.value = ''
  const previous = new Set(selected.value)
  try {
    const result = await sentinelRequest<Search>('/search', {
      ...queryParameters(), authorized: true, plan_id: queryPlan.value?.plan_id,
    })
    if (revision !== job) return
    clearResults()
    found.value = result
    selected.value = result.products.filter(p => previous.has(p.id)).map(p => p.id)
    if (resultsPanel.value) resultsPanel.value.open = true
  } catch (error) { if (revision === job) queryError.value = describe(error) }
  finally { if (revision === job) { loading.value = ''; authorized.value = false; queryPlan.value = null } }
}
function inspect(product: Product) { inspected.value = product; previewUrl.value = ''; previewError.value = '' }
function preview() {
  if (!found.value || found.value.preview_allowed === false || !inspected.value?.quicklook_id) return
  previewError.value = ''
  previewUrl.value = localImageryUrl(`/api/sentinel/preview/${found.value.search_id}/${inspected.value.id}`)
}
async function refreshLibrary() {
  if (disposed) return
  const request = ++libraryRevision
  libraryLoading.value = true
  try {
    const result = await sentinelRequest<Library>('/library')
    if (disposed || request !== libraryRevision) return
    library.value = result
    libraryError.value = ''
    if (catalogPreviewId && !result.products.some(item => item.id === catalogPreviewId && imageryIsReady(item))) {
      raster.value = null
      catalogPreviewId = null
    }
  } catch (error) {
    if (disposed || request !== libraryRevision) return
    libraryError.value = describe(error)
    library.value = { products: [], originals: [] }
    if (catalogPreviewId) {
      raster.value = null
      catalogPreviewId = null
    }
  } finally {
    if (!disposed && request === libraryRevision) libraryLoading.value = false
  }
}
async function refresh(quiet = false) {
  if (refreshing || disposed) return
  refreshing = true
  try {
    const [nextStatus, nextJobs] = await Promise.all([
      sentinelRequest<SentinelStatus>('/status'), sentinelRequest<ImageryJob[]>('/jobs'),
    ])
    if (disposed) return
    const finished = receivedJobs && nextJobs.some(job => (job.status === 'verified' || job.status === 'succeeded') &&
      !jobs.value.some(previous => previous.id === job.id && previous.status === job.status))
    status.value = nextStatus
    jobs.value = nextJobs
    receivedJobs = true
    if (finished) void refreshLibrary()
  } catch (error) { if (!quiet && !disposed) jobError.value = describe(error) }
  finally { refreshing = false }
}
async function act(path: string, body: unknown = {}) {
  if (submitting.value) return
  submitting.value = true; jobError.value = ''
  try { await sentinelRequest(path, body); await refresh() }
  catch (error) { if (!disposed) jobError.value = describe(error) }
  finally { submitting.value = false }
}
async function testConnection() {
  if (authTesting.value) return
  authTesting.value = true; authError.value = ''
  try { await sentinelRequest('/auth/test', { confirmed: true }) }
  catch (error) { if (!disposed) authError.value = describe(error) }
  finally { authTesting.value = false; await refresh() }
}
function download() {
  if (!found.value || !selected.value.length || !downloadConfirmed.value || !downloadReady.value) return
  downloadConfirmed.value = false
  void act('/jobs/download', { search_id: found.value.search_id, ids: selected.value, confirmed: true, auto_process: true, mask_scl: mask.value, plan_id: plan.value?.plan_id })
}
function processSelection() {
  if (!found.value || !selected.value.length || !selected.value.every(id => originals.value.has(id))) return
  void act('/jobs/process', { search_id: found.value.search_id, ids: selected.value, confirmed: true, mask_scl: mask.value })
}
const best = computed(() => recommendImagery(library.value.products, route.value?.segments ?? []))
watch(best, match => {
  if (match && scope.value === 'route' && !catalogPreviewId && !raster.value && !area.value) display(match.item)
})
const metadataFields = ref<Record<string, string>>({})
const gridSummary = ref('')
const fieldLabels: Record<string, string> = { source: '来源', source_id: '来源标识', source_reference: '出处',
  acquired_on: '成像日期 YYYY-MM-DD', archived_on: '归档日期 YYYY-MM-DD', license: '许可', attribution: '署名',
  bands: 'RGB 波段名（逗号分隔）', sample_type: '像元类型' }
async function inspectFile() {
  const file = localTiff.value?.files?.[0]
  metadataFields.value = {}; gridSummary.value = ''; localImportError.value = ''
  if (!file) return
  localImporting.value = true
  try {
    const grid = await inspectGeoTiff(file)
    gridSummary.value = grid.crs + ' · ' + grid.width + ' × ' + grid.height
    metadataFields.value = Object.fromEntries(Object.entries(grid.fields).map(([key, v]) => [key, Array.isArray(v) ? v.join(',') : v]))
  } catch (e) { localImportError.value = describe(e) }
  finally { localImporting.value = false }
}
function cancelSearch() {
  area.value = null; revision++; loading.value = ''; authorized.value = false; queryPlan.value = null
  queryError.value = ''; clearResults()
}
async function findImages() {
  if (scope.value !== 'route') { scope.value = 'route'; await nextTick() }
  raster.value = null; catalogPreviewId = null
  await generate()
}
function confirmQuery() {
  if (!area.value || !trackId.value || scope.value !== 'route' || loading.value) return
  authorized.value = true
  void discover()
}
async function importLocalImage() {
  if (localImporting.value) return
  const tiff = localTiff.value?.files?.[0]
  const fields = metadataFields.value
  const metadata = localMetadata.value?.files?.[0] ?? (gridSummary.value ? new File([JSON.stringify({
    ...fields, bands: fields.bands.split(/[,，]/).map(v => v.trim()),
  })], 'source.json') : null)
  localImportError.value = ''
  localImportMessage.value = ''
  if (!tiff || !metadata) { localImportError.value = '请选择有效的 GeoTIFF 并核对来源信息。'; return }
  localImporting.value = true
  try {
    const result = await importLocalGeoTiff(tiff, metadata)
    if (disposed) return
    libraryDate.value = ''
    relatedOnly.value = false
    localImportMessage.value = result.duplicate ? '相同影像和来源已登记。' : '已登记到本地影像库。'
    gridSummary.value = ''; metadataFields.value = {}
    if (localTiff.value) localTiff.value.value = ''
    if (localMetadata.value) localMetadata.value.value = ''
    await refreshLibrary()
  } catch (error) { if (!disposed) localImportError.value = describe(error) }
  finally { if (!disposed) localImporting.value = false }
}
function display(item: DisplayProduct) {
  if (!imageryIsReady(item)) return
  catalogPreviewId = item.id
  raster.value = { bounds: item.bounds, url: localImageryUrl(item.image_url), categorical: false,
    legend: [], note: item.attribution }
}
async function showExisting() {
  jobError.value = ''
  try {
    const item = await getLocalImagery()
    if (!item.available || !item.bounds || !item.image_url) throw new Error(item.message || '现有本机影像不可用')
    catalogPreviewId = null
    raster.value = { bounds: item.bounds, url: localImageryUrl(item.image_url), categorical: false,
      legend: [], note: item.attribution ?? '' }
  } catch (error) { jobError.value = describe(error) }
}
onMounted(() => {
  void refresh()
  void refreshLibrary()
  timer = globalThis.setInterval(() => void refresh(true), 1800)
})
onBeforeUnmount(() => { disposed = true; revision++; globalThis.clearInterval(timer) })
</script>

<template>
  <MapWorkbench
    title="遥感数据"
    :context="isWugongshan ? '武功山公开研究区' : scope === 'public' ? '慕尼黑公开测试区' : route?.name || '尚未导入 GPX'"
    panel-title="影像工具"
    single-panel-toggle
    help="拖动地图或用方向键平移。绿色为检索 AOI，金色为产品足迹，蓝色为所选足迹在 AOI 内的联合覆盖。"
  >
    <template #map>
      <LandscapeMap
        :route="scope === 'route' ? route : null"
        :raster="raster"
        :dem-bounds="null"
        :observer="null"
        :overlays="overlays"
        visible
        :opacity="1"
        layer-name="sentinel"
        map-label="Sentinel-2 路线与影像范围"
        empty-message="从右侧本地影像库选择「地图预览」，或切换到当前路线。"
      />
    </template>
    <section class="gis-group route-first">
      <strong>当前路线 · {{ route?.name || '尚未导入' }}</strong>
      <p>专题影像可按日期保留和贴地。切换连续底图请到路线分析或三维场景。</p>
      <button
        v-if="!trackId"
        class="gis-primary"
        @click="emit('import')"
      >
        导入 GPX
      </button>
      <template v-else>
        <p v-if="libraryLoading">
          正在核验本地影像…
        </p>
        <p
          v-else-if="libraryError"
          role="alert"
        >
          本地目录无法读取。{{ libraryError }}
        </p>
        <template v-else-if="best">
          <strong>推荐 · {{ best.item.acquired.slice(0, 10) }}</strong>
          <p>已处理、已登记 · {{ best.percent < 100 ? '部分覆盖' : '范围覆盖' }} {{ best.percent.toFixed(1) }}% 路线记录点。云与空值可能减少有效覆盖。三维按匹配的 DEM 核验贴地条件。</p>
          <button
            class="gis-primary"
            @click="emit('scene', best.item.id)"
          >
            在三维显示
          </button>
          <button
            v-if="raster?.url !== localImageryUrl(best.item.image_url)"
            @click="display(best.item)"
          >
            地图预览
          </button>
          <button
            v-else
            @click="raster = null; catalogPreviewId = null"
          >
            隐藏预览
          </button>
        </template>
        <p v-else>
          本机暂无覆盖路线记录点的可用影像。
        </p>
        <button
          v-if="!area || scope !== 'route'"
          :class="{ 'gis-primary': !best }"
          :disabled="!!loading"
          @click="findImages"
        >
          查找影像
        </button>
        <template v-if="area && scope === 'route'">
          <p>本机已计算 {{ buffer }} m 缓冲。仅向 Copernicus 发送下列可反映位置的范围与检索条件，不发 GPX 或路线名称。</p>
          <p>{{ start }} 至 {{ end }} UTC · 整景云量 ≤ {{ maxCloud }}% · AOI 足迹覆盖 ≥ {{ minCoverage }}%</p>
          <details>
            <summary>待发送范围 · {{ area.external_bounds.length }} 个包围盒</summary>
            <p
              v-for="box in area.external_bounds"
              :key="box.join(',')"
            >
              {{ box.join(' / ') }}
            </p>
          </details>
          <button
            class="gis-primary"
            :disabled="!!loading"
            @click="confirmQuery"
          >
            同意本次发送并检索
          </button>
          <button @click="cancelSearch">
            取消
          </button>
        </template>
        <p
          v-if="loading || queryError"
          role="status"
        >
          {{ loading || queryError }}
        </p>
        <p v-if="found">
          已发现 {{ found.products.length }} 景，详见产品结果。检索不包含下载授权。
        </p>
      </template>
      <p v-if="status && !status.download_configured">
        真实下载暂未开放。CDSE 认证{{ authLabels[status.auth.state] }}，可查看下方配置说明或导入本机 GeoTIFF。仅配置令牌无法解除传输限制。
      </p>
    </section>
    <details
      class="gis-group"
    >
      <summary>本地影像库</summary>
      <p
        class="library-state"
        role="status"
      >
        {{ libraryLoading ? '正在核验本机影像…' : libraryError ? '本机目录读取失败，请刷新。' : '本机已有 ' + library.products.length + ' 份影像' }}
        · 可手动导入 GeoTIFF
        <br>{{ status?.download_configured === false ? '真实下载暂未开放' : '在线下载需单独授权' }}
      </p>
      <div class="sentinel-form library-filters">
        <label class="sentinel-check"><input
          v-model="relatedOnly"
          type="checkbox"
          :disabled="!trackId"
        >仅显示适用于当前路线的影像</label>
        <label>成像日期 <input
          v-model="libraryDate"
          type="date"
        ></label>
        <button
          type="button"
          @click="showExisting"
        >
          预览既有本机 Sentinel-2
        </button>
        <button
          type="button"
          :disabled="libraryLoading"
          @click="refreshLibrary"
        >
          {{ libraryLoading ? '正在核验影像目录…' : '刷新影像目录' }}
        </button>
      </div>
      <p
        v-if="libraryError"
        class="sentinel-error"
        role="alert"
      >
        {{ libraryError }}
      </p>
      <p v-else-if="!visibleLibrary.length && !libraryLoading">
        暂无符合筛选条件的本地影像产品。
      </p>
      <article
        v-for="item in visibleLibrary"
        :key="item.id"
        class="sentinel-result"
      >
        <strong>{{ item.acquired.slice(0, 10) }} · {{ item.kind === 'local_geotiff' ? '已归档本地影像 · ' + item.local_source.source_id : 'CDSE 工作台真彩色' }}</strong>
        <p v-if="item.kind === 'local_geotiff'">
          有效像元 {{ item.valid_pct.toFixed(1) }}% · {{ imageryAvailabilityLabels[item.availability] }}
        </p>
        <p v-else>
          有效像元 {{ item.valid_pct.toFixed(1) }}% · 局部云量 {{ item.local_cloud_pct == null ? '未计算' : item.local_cloud_pct.toFixed(1) + '%' }} · {{ imageryAvailabilityLabels[item.availability] }}
        </p>
        <p class="library-credit">
          {{ item.attribution }}<span v-if="item.kind === 'local_geotiff'"> · {{ item.local_source.license }}</span>
        </p>
        <details>
          <summary>数据血缘与文件</summary>
          <template v-if="item.kind === 'local_geotiff'">
            <p>{{ item.local_source.source }} · {{ item.local_source.source_reference }}</p>
            <p>归档 {{ item.local_source.archived_on }}</p>
            <p>{{ item.crs }} · {{ item.width }} × {{ item.height }} 像元 · 像元间隔 {{ item.resolution_degrees.join(' × ') }}° · {{ item.bands.join(' / ') }} · NoData {{ item.nodata }}</p>
            <p>{{ item.local_source.sample_type === 'rendered_rgb' ? '源文件为已渲染 RGB' : '源文件为归档 DN' }}。显示件为派生 RGBA。</p>
            <p>源 TIFF SHA-256 {{ item.files['source.tif']?.sha256 }}</p>
          </template>
          <template v-else>
            <p>{{ item.crs }} · 约 {{ item.nominal_resolution_m }} m · {{ item.bands.join(' / ') }} · AOI 缓冲 {{ item.aoi.buffer_m }} m。{{ item.attribution }}</p>
            <p
              v-for="source in item.sources"
              :key="source.product.id"
            >
              {{ source.product.name }} · 下载 {{ source.downloaded }} · SHA256 {{ source.sha256 }}
            </p>
          </template>
          <p>data/remote_sensing/sentinel-l2a/{{ item.local_directory }}</p>
          <p>PNG SHA-256 {{ item.files['display.png']?.sha256 }}</p>
        </details>
        <div class="sentinel-actions">
          <button
            type="button"
            :disabled="!imageryIsReady(item)"
            @click="display(item)"
          >
            地图预览
          </button>
          <button
            type="button"
            :disabled="!imageryIsReady(item) || !imageryMatchesRoute(item, trackId, route?.bounds)"
            @click="emit('scene', item.id)"
          >
            在三维显示
          </button>
        </div>
      </article>
      <details v-if="library.originals.length">
        <summary>已验证原始 ZIP（{{ library.originals.length }}）</summary>
        <article
          v-for="item in library.originals"
          :key="item.product.id"
          class="sentinel-result"
        >
          <strong>{{ item.product.name }}</strong>
          <p>{{ item.file_present ? 'ZIP 存在' : 'ZIP 缺失' }} · {{ item.downloaded }}</p>
          <p>data/remote_sensing/sentinel-l2a/{{ item.path }} · SHA256 {{ item.sha256 }}</p>
        </article>
      </details>
    </details>
    <details
      class="gis-group"
    >
      <summary>导入本地 GeoTIFF</summary>
      <div class="sentinel-import-help">
        <p>选取文件自动读取标签，核对缺项或提供来源 JSON 覆盖表单。</p>
        <MetricHelp
          label="本地影像格式"
          explanation="支持 EPSG:4326 三波段影像，不超过 32 MiB。请核对许可、获取日期及红、绿、蓝波段顺序。"
        />
      </div>
      <form
        class="sentinel-form"
        @submit.prevent="importLocalImage"
      >
        <label>GeoTIFF 文件 <input
          ref="localTiff"
          type="file"
          accept=".tif,.tiff,image/tiff"
          aria-label="选择本地 GeoTIFF"
          :disabled="localImporting"
          @change="inspectFile"
        ></label>
        <details
          v-if="gridSummary"
          open
        >
          <summary>{{ gridSummary }} · 核对来源</summary>
          <label
            v-for="(label, key) in fieldLabels"
            :key="key"
          >{{ label }}
            <select
              v-if="key === 'sample_type'"
              v-model="metadataFields[key]"
            >
              <option value="">请确认</option>
              <option value="archived_dn">原始 DN</option>
              <option value="rendered_rgb">渲染 RGB</option>
            </select>
            <input
              v-else
              v-model="metadataFields[key]"
            >
          </label>
        </details>
        <label>来源 JSON（可选） <input
          ref="localMetadata"
          type="file"
          accept=".json,application/json"
          aria-label="选择影像来源 JSON"
          :disabled="localImporting"
        ></label>
        <button
          type="submit"
          class="gis-primary"
          :disabled="localImporting"
        >
          {{ localImporting ? '正在核验并入库…' : '确认导入影像' }}
        </button>
      </form>
      <p
        v-if="localImportMessage"
        role="status"
      >
        {{ localImportMessage }}
      </p>
      <p
        v-if="localImportError"
        class="sentinel-error"
        role="alert"
      >
        {{ localImportError }}
      </p>
    </details>
    <details class="gis-group">
      <summary>高级选项 · Earth Search 试验</summary>
      <EarthSearchPanel @registered="refreshLibrary" />
    </details>
    <details
      class="gis-group"
    >
      <summary>高级选项 · 路线与检索范围</summary>
      <label>检索范围 <select v-model="scope">
        <option value="wugongshan">武功山公开研究区</option>
        <option value="public">慕尼黑公开测试区</option>
        <option value="route">当前路线分段缓冲</option>
      </select></label>
      <button
        v-if="scope === 'route' && !route"
        class="gis-primary"
        type="button"
        @click="emit('import')"
      >
        导入 GPX
      </button>
      <form
        v-else
        class="sentinel-form"
        @submit.prevent="generate"
      >
        <label v-if="scope === 'route'">两侧缓冲距离（m） <input
          v-model.number="buffer"
          type="number"
          min="100"
          max="5000"
          step="1"
          required
        ></label>
        <div class="sentinel-actions">
          <button
            type="submit"
            :disabled="!!loading"
          >
            生成 AOI
          </button>
          <button
            v-if="scope === 'route'"
            type="button"
            @click="buffer = 1000"
          >
            恢复 1 km
          </button>
        </div>
      </form>
      <p v-if="area">
        {{ isWugongshan ? '本机教学区' : scope === 'public' ? '公开测试区' : '检索缓冲区' }} {{ (area.area_m2 / 1e6).toFixed(2) }} km²。
      </p>
    </details>
    <details
      class="gis-group"
    >
      <summary>CDSE 认证与续期</summary>
      <p role="status">
        {{ status?.auth?.state === 'refreshing' ? authLabels.refreshing : authTesting ? '正在测试连接…' : status?.auth ? authLabels[status.auth.state] : '正在检查本机配置…' }}{{ status?.auth?.last_success_at ? ` · 最近成功 ${new Date(status.auth.last_success_at).toLocaleString('zh-CN')}` : '' }}
      </p>
      <p v-if="status?.auth?.message">
        {{ status.auth.message }}
      </p>
      <p
        v-if="authError"
        class="gis-error"
        role="alert"
      >
        {{ authError }}
      </p>
      <button
        type="button"
        :disabled="authTesting || !status?.download_configured"
        @click="testConnection"
      >
        测试 CDSE 连接
      </button>
      <details>
        <summary>本机配置或重新授权</summary>
        <p>
          从 <a
            href="https://documentation.dataspace.copernicus.eu/APIs/OData.html#product-download"
            target="_blank"
            rel="noreferrer"
          >CDSE 官方授权入口说明</a> 获取 Refresh Token。使用启动 HikingGIS 的同一 Windows 用户，在项目目录打开 PowerShell，运行以下命令并在无回显提示中粘贴。随后点击测试连接。
        </p>
        <pre>$env:PYTHONPATH='backend/.deps;backend'
python scripts/configure_cdse.py</pre>
      </details>
    </details>
    <details
      class="gis-group"
    >
      <summary>高级选项 · 日期、云量与检索</summary>
      <p>Copernicus Data Space Ecosystem。公开目录检索无需令牌。</p>
      <form
        class="sentinel-form"
        @submit.prevent="discover"
      >
        <div class="sentinel-fields">
          <label>起始日期（UTC）<input
            v-model="start"
            type="date"
            :disabled="!!loading"
            required
          ></label>
          <label>结束日期（UTC）<input
            v-model="end"
            type="date"
            :disabled="!!loading"
            required
          ></label>
          <label>最高整景云量（%）<input
            v-model.number="maxCloud"
            type="number"
            min="0"
            max="100"
            :disabled="!!loading"
            required
          ></label>
          <label>最低足迹覆盖（%）<input
            v-model.number="minCoverage"
            type="number"
            min="0"
            max="100"
            step="0.1"
            :disabled="!!loading"
            required
          ></label>
        </div>
        <p>整景云量来自官方元数据。覆盖率基于足迹与 AOI 面积；局部云量需要处理后估算。</p>
        <details v-if="area">
          <summary>查看将发送的范围（W / S / E / N）</summary>
          <p
            v-for="box in area.external_bounds"
            :key="box.join(',')"
          >
            {{ box.map(n => n.toFixed(2)).join(' / ') }}
          </p>
        </details>
        <template v-if="isWugongshan">
          <label class="sentinel-check"><input
            v-model="includePreview"
            type="checkbox"
            :disabled="!!loading"
          >许可范围包含手动读取官方快览</label>
          <button
            type="button"
            :disabled="!area || !!loading"
            @click="reviewQuery"
          >
            核对本次查询
          </button>
          <p v-if="queryPlan">
            CDSE Sentinel‑2 L2A。UTC {{ queryPlan.start_utc }}（含）至 {{ queryPlan.end_utc_exclusive }}（不含）。
            最多 {{ queryPlan.max_pages }} 页，每页 {{ queryPlan.page_size }} 项。{{ queryPlan.include_preview ? '包含手动快览。' : '仅目录元数据。' }}
          </p>
        </template>
        <label class="sentinel-check"><input
          v-model="authorized"
          type="checkbox"
          :disabled="!area || !!loading || (isWugongshan && !queryPlan)"
        >同意本次将上述包围盒和日期发送给 Copernicus。不发送 GPX、轨迹点或路线名称。</label>
        <button
          class="gis-primary"
          type="submit"
          :disabled="!area || !authorized || !!loading || (isWugongshan && !queryPlan)"
        >
          授权并检索
        </button>
      </form>
      <p
        v-if="loading"
        role="status"
      >
        {{ loading }}
      </p>
      <p
        v-if="queryError"
        class="gis-error"
        role="alert"
      >
        {{ queryError }}
      </p>
    </details>
    <details
      ref="resultsPanel"
      class="gis-group"
    >
      <summary>产品结果与选择{{ found ? `（${sorted.length}）` : '' }}</summary>
      <p v-if="!found">
        生成 AOI 后可授权检索。
      </p>
      <p v-else-if="!sorted.length">
        已查阅的目录页没有符合条件的影像。可调整日期、整景云量或覆盖要求。
      </p>
      <p v-if="found?.truncated">
        本次最多读取四页远端候选，请缩短日期以进一步检索。
      </p>
      <p v-if="found?.skipped">
        跳过 {{ found.skipped }} 条无法使用的记录。
      </p>
      <label v-if="sorted.length">排序 <select v-model="order"><option value="coverage">AOI 覆盖</option><option value="date">成像时间</option><option value="cloud">整景云量</option></select></label>
      <article
        v-for="product in visibleResults"
        :key="product.id"
        class="sentinel-result"
      >
        <label class="sentinel-check"><input
          v-model="selected"
          type="checkbox"
          :value="product.id"
          :disabled="selected.length >= (isWugongshan ? 1 : 8) && !selected.includes(product.id)"
        >选择 {{ product.platform }} · {{ product.tile }} · {{ product.acquired.slice(0, 10) }}</label>
        <p>AOI {{ product.coverage_pct.toFixed(1) }}% · 整景云量 {{ product.cloud_pct == null ? '未提供' : product.cloud_pct.toFixed(1) + '%' }} · {{ formatBytes(product.size_bytes) }} · {{ product.online === true ? '在线' : product.online === false ? '离线' : '状态未提供' }} · {{ originals.has(product.id) ? '已登记原始 ZIP' : '本机未登记' }}</p>
        <button
          type="button"
          :aria-pressed="inspected?.id === product.id"
          @click="inspect(product)"
        >
          查看足迹与详情
        </button>
      </article>
      <div
        v-if="sorted.length > 10"
        class="sentinel-actions"
      >
        <button
          type="button"
          :disabled="page === 0"
          @click="page--"
        >
          上一页
        </button>
        <button
          type="button"
          :disabled="(page + 1) * 10 >= sorted.length"
          @click="page++"
        >
          下一页
        </button>
      </div>
      <div
        v-if="inspected"
        class="sentinel-result"
      >
        <strong>{{ inspected.name }}</strong>
        <p>ID {{ inspected.id }}。成像 {{ inspected.acquired }}；处理 {{ inspected.processed || '未提供' }}。路线局部云量未计算。</p>
        <p v-if="inspected.catalogue_coverage_pct != null">
          目录外发矩形覆盖 {{ inspected.catalogue_coverage_pct.toFixed(1) }}%，本机教学区覆盖 {{ inspected.coverage_pct.toFixed(1) }}%。
        </p>
        <button
          v-if="inspected.quicklook_id && found?.preview_allowed !== false"
          type="button"
          @click="preview"
        >
          读取官方快览
        </button>
        <p v-else>
          {{ found?.preview_allowed === false ? '本次仅授权目录，可查看产品足迹。' : '暂无在线快览，可查看产品足迹。' }}
        </p>
        <p v-if="previewUrl">
          来源为 Copernicus 官方快览，仅用于选景。
        </p>
        <img
          v-if="previewUrl && !previewError"
          :src="previewUrl"
          alt="所选 Sentinel-2 产品官方低分辨率快览"
          @error="previewError = '官方快览读取失败，可继续查看足迹。'"
        >
        <p
          v-if="previewError"
          role="status"
        >
          {{ previewError }}
        </p>
      </div>
      <p
        v-if="selected.length"
        aria-live="polite"
      >
        已选 {{ selected.length }} 景。{{ coverage ? `联合足迹覆盖 ${coverage.coverage_pct.toFixed(1)}%。` : '' }}预计原始 ZIP 合计 {{ formatBytes(total) }}。兼容景可生成 1 项真彩色产品。
      </p>
      <details
        v-if="selectedProducts.length"
        open
      >
        <summary>下载范围与本机占用</summary>
        <ul v-if="plan">
          <li
            v-for="product in selectedProducts"
            :key="product.id"
          >
            {{ product.id }} · Sentinel-2 L2A {{ product.platform }} · 成像 {{ product.acquired }} · {{ formatBytes(product.size_bytes) }} · AOI 覆盖 {{ product.coverage_pct.toFixed(1) }}% · 整景云量 {{ product.cloud_pct == null ? '未提供' : product.cloud_pct.toFixed(1) + '%' }}。{{ originals.has(product.id) ? '复用已登记 ZIP' : '新下载' }}。
            <template v-if="isWugongshan">
              {{ product.name }} · 瓦片 {{ product.tile }} · 基线 N{{ product.baseline }} · {{ product.online === true ? '在线' : '未确认在线' }}。
            </template>
          </li>
        </ul>
        <template v-if="plan">
          <p>来源 {{ plan.download_source }} · 下载上限 {{ plan.required_bytes }} 字节。原始 ZIP 目录 {{ plan.storage_root }}\raw。新增下载预算 {{ formatBytes(plan.required_bytes) }} · 当前可用 {{ formatBytes(plan.storage_free_bytes) }} · 系统保留 {{ formatBytes(plan.storage_reserve_bytes) }}。</p>
          <p>后续处理生成 {{ plan.outputs.join('、') }}，需要另留 {{ formatBytes(plan.process_required_bytes) }} 工作空间。输出大小取决于 AOI、有效像元和压缩率。</p>
          <p v-if="isWugongshan">
            同卷预计峰值 {{ formatBytes(plan.peak_required_bytes) }}，峰值时预计余量 {{ formatBytes(Math.max(0, plan.available_after_peak_bytes)) }}。下载方 {{ plan.download_source }}。
          </p>
          <p v-if="isWugongshan && plan.products.length === 1">
            最终 ZIP {{ plan.products[0].zip_path }}。传输暂存使用同卷 .staging，派生文件另存于 products。
          </p>
          <p v-if="pendingProducts.length > 1">
            每次只确认下载一景新影像。下载完成后可选择多个已验证产品处理。
          </p>
          <p v-else-if="plan.products.some(item => item.occupied || item.over_limit)">
            选景包含已占用目录或超过下载上限的产品。
          </p>
          <p v-else-if="plan.storage_free_bytes < plan.storage_reserve_bytes + (downloadBudget ?? 0)">
            当前可用空间低于下载预算和保留空间之和。
          </p>
          <label
            v-if="pendingProducts.length"
            class="sentinel-check"
          ><input
            v-model="downloadConfirmed"
            type="checkbox"
            :disabled="!downloadReady || submitting"
          >我确认下载上述单景，核验后自动处理、登记到本机库，接受所列空间占用。{{ isWugongshan ? '允许本次按需续期，初次下载遇 401 最多换发一次。' : '' }}</label>
        </template>
        <p>
          派生影像保留 Copernicus 来源署名。
          <a
            href="https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice"
            target="_blank"
            rel="noreferrer"
          >数据使用许可</a>
        </p>
      </details>
      <button
        v-if="found && pendingProducts.length && status?.download_configured"
        type="button"
        class="gis-primary"
        :disabled="!downloadReady || !downloadConfirmed || submitting"
        @click="download"
      >
        确认下载所选影像
      </button>
      <button
        v-if="selected.length && selected.every(id => originals.has(id))"
        type="button"
        :disabled="submitting"
        @click="processSelection"
      >
        处理所选已验证影像
      </button>
    </details>
    <details
      class="gis-group"
      :open="!!jobs.length || !!jobError"
    >
      <summary>下载与处理任务（{{ jobs.length }}）</summary>
      <p v-if="status">
        可用空间 {{ formatBytes(status.storage_free_bytes) }}，保留阈值 {{ formatBytes(status.storage_reserve_bytes) }}。
      </p>
      <p v-if="!jobs.length">
        暂无本机影像任务。
      </p>
      <label class="sentinel-check"><input
        v-model="mask"
        type="checkbox"
      >处理时使用 SCL 去除云、阴影和雪</label>
      <p
        v-if="jobError"
        class="gis-error"
        role="alert"
      >
        {{ jobError }}
      </p>
      <article
        v-for="job in jobs"
        :key="job.id"
        class="sentinel-result"
      >
        <strong>{{ job.kind === 'download' ? '下载' : '真彩色处理' }} · {{ jobLabels[job.status] || job.status }}</strong>
        <p>{{ job.products.length }} 景 · {{ job.message }}</p>
        <p v-if="job.kind === 'download'">
          已读取 {{ formatBytes(job.bytes_done) }} / {{ formatBytes(job.bytes_total) }}
        </p>
        <progress
          v-if="job.kind === 'download' && job.bytes_total && activeJobs.has(job.status)"
          :value="job.bytes_done"
          :max="job.bytes_total"
          aria-label="下载进度"
        />
        <button
          v-if="activeJobs.has(job.status)"
          type="button"
          :disabled="submitting || job.cancel_requested"
          @click="act(`/jobs/${job.id}/cancel`)"
        >
          取消任务
        </button>
        <p v-else-if="job.kind === 'download' && job.track_id === wugongshanAOIId && ['interrupted', 'cancelled', 'failed'].includes(job.status)">
          重新选景并核对预算后，可再次确认下载。
        </p>
        <button
          v-else-if="['interrupted', 'cancelled', 'failed'].includes(job.status)"
          type="button"
          :disabled="submitting"
          @click="act(`/jobs/${job.id}/retry`)"
        >
          重试处理任务
        </button>
        <button
          v-if="job.status === 'verified' && !job.process_id"
          type="button"
          :disabled="submitting"
          @click="act(`/jobs/${job.id}/process`, { mask_scl: mask })"
        >
          生成路线真彩色
        </button>
      </article>
    </details>
  </MapWorkbench>
</template>

<style scoped>
.route-first { padding: 14px; border-left: 3px solid #297257; background: #f1f7f3; line-height: 1.6; overflow-wrap: anywhere; }
.route-first button { margin: 4px 6px 4px 0; }
.sentinel-import-help { display: flex; align-items: center; gap: 4px; }

.sentinel-form { display: grid; gap: 8px; }
.sentinel-form label:not(.sentinel-check),.sentinel-fields label { display: grid; gap: 3px; min-width: 0; }
.sentinel-fields { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 7px; }
.sentinel-check { display: flex; align-items: start; line-height: 1.5; gap: 6px; }
.sentinel-check input { flex: none; width: 18px; height: 18px; accent-color: #245f49; }
.sentinel-result { padding: 9px 0; border-top: 1px solid var(--gis-line); }
.sentinel-result img { max-width: 100%; display: block; }
.sentinel-actions { display: flex; flex-wrap: wrap; gap: 5px; }
.library-state { padding: 8px 10px; border-left: 3px solid var(--gis-green); background: #edf2ef; color: var(--gis-ink); }
.library-credit { color: var(--gis-muted); }
.library-filters { margin-bottom: 12px; }
.sentinel-result { overflow-wrap: anywhere; line-height: 1.5; }
.sentinel-result strong { font-size: 14px; }
.sentinel-result summary { cursor: pointer; font-size: 13px; color: var(--gis-green); }
.sentinel-result .sentinel-actions { margin-top: 8px; }
.sentinel-result .sentinel-actions button { flex: 1; }
</style>
