<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { createCatalog, getCatalogDatasets, getCatalogStatus, getCatalogProducts, getCatalogJobs, getCatalogTins, getCatalogReconciliation, getCatalogProduct, verifyCatalogProduct, getCatalogJobEvents, runProductVerificationJob, retryProductVerificationJob, getSavedRoutes, saveCurrentRoute, loadSavedRoute, linkCurrentRouteProduct, getCatalogRecovery, type SavedRoute, type CatalogDataset, type CatalogStatus, type CatalogProduct, type CatalogJob, type CatalogTin, type Reconciliation } from '../api'
import { currentTrack } from '../currentTrack'
import { getCacheIndexes, cleanupCacheIndexes, retryChunkedGrid, getLandscapeArtifacts, landscapeArtifactUrl, type LandscapeArtifact, type CacheIndex } from '../api'

const status = ref<CatalogStatus | null>(null)
const datasets = ref<CatalogDataset[]>([])
const products = ref<CatalogProduct[]>([])
const jobs = ref<CatalogJob[]>([])
const recovery = ref<Array<{ job_id: string; assessment: string; message: string; retry_verification: boolean }>>([])
const recoveryError = ref('')
const landscapeArtifacts = ref<LandscapeArtifact[]>([])
const landscapeError = ref('')
const cacheItems = ref<CacheIndex[]>([])
const cacheCounts = ref<Record<string, number> | null>(null)
const cacheSelection = ref<string[]>([])
const cacheMessage = ref('')
const cacheLoading = ref(false)
const tins = ref<CatalogTin[]>([])
const savedRoutes = ref<SavedRoute[]>([])
const routeLoading = ref(false)
const routeMessage = ref('')
const linkMessage = ref('')
const reconciliation = ref<Reconciliation | null>(null)
const reconciliationError = ref('')
const reconciliationLoading = ref(false)
const productDetailId = ref<string | null>(null)
const productDetail = ref<{ routes: number; children: number; jobs: number } | null>(null)
const productDetailError = ref('')
const productDetailLoading = ref(false)
const productVerification = ref<{ valid: boolean; message?: string; vertex_count?: number; triangle_count?: number } | null>(null)
const productVerifyLoading = ref(false)
const jobDetailId = ref<string | null>(null)
const jobEvents = ref<Array<{ action: string; occurred_at: string }>>([])
const jobEventsError = ref('')
const jobEventsLoading = ref(false)
const jobRunLoading = ref(false)
const jobRunMessage = ref('')
let productRequestVersion = 0
let verifyRequestVersion = 0
let jobRequestVersion = 0
let reconciliationVersion = 0
const loading = ref(false)
const error = ref('')
let disposed = false
async function inspectCache() {
  cacheLoading.value = true; cacheMessage.value = ''; cacheSelection.value = []
  try {
    const result = await getCacheIndexes()
    if (!disposed) { cacheItems.value = result.indexes; cacheCounts.value = result.counts }
  } catch (cause) { if (!disposed) cacheMessage.value = cause instanceof Error ? cause.message : '缓存检查失败' }
  finally { if (!disposed) cacheLoading.value = false }
}
async function cleanupCache() {
  const selected = cacheItems.value.filter(item => item.status === 'unreferenced' && item.sha256 && cacheSelection.value.includes(item.index_id))
  if (!selected.length || !window.confirm(`确认删除选中的 ${selected.length} 个未引用缓存索引？此操作不会删除 DEM 或地形产品。`)) return
  cacheLoading.value = true
  try {
    const result = await cleanupCacheIndexes(selected.map(item => ({ index_id: item.index_id, sha256: item.sha256! })))
    if (!disposed) { await inspectCache(); cacheMessage.value = `已清理 ${result.removed} 项；失败 ${result.failed_index_ids.length} 项。` }
  } catch (cause) { if (!disposed) cacheMessage.value = cause instanceof Error ? cause.message : '缓存清理失败' }
  finally { if (!disposed) cacheLoading.value = false }
}
let catalogProbe: globalThis.AbortController | undefined
async function refresh() {
  catalogProbe?.abort()
  const probe = new globalThis.AbortController()
  catalogProbe = probe
  loading.value = true
  error.value = ''
  try {
    const result = await getCatalogStatus(probe.signal)
    const [items, catalogProducts, catalogJobs, catalogTins, routes] = result.available
      ? await Promise.all([getCatalogDatasets(), getCatalogProducts(), getCatalogJobs(), getCatalogTins(), getSavedRoutes()])
      : [{ datasets: [] }, { products: [] }, { jobs: [] }, { tins: [] }, { routes: [] }]
    if (!disposed && !probe.signal.aborted) {
      status.value = result; datasets.value = items.datasets; products.value = catalogProducts.products; jobs.value = catalogJobs.jobs; tins.value = catalogTins.tins; savedRoutes.value = routes.routes
      // Previously fetched details may no longer represent the refreshed directory.
      productRequestVersion++; verifyRequestVersion++; jobRequestVersion++
      productDetailId.value = null; productDetail.value = null; productVerification.value = null
      productDetailLoading.value = false; productVerifyLoading.value = false; productDetailError.value = ''
      jobDetailId.value = null; jobEvents.value = []; jobEventsLoading.value = false; jobEventsError.value = ''
      reconciliationVersion++; reconciliationLoading.value = false; reconciliation.value = null; reconciliationError.value = ''
      recovery.value = []; recoveryError.value = ''
      landscapeArtifacts.value = []; landscapeError.value = ''
      if (result.available) {
        void getLandscapeArtifacts().then(result => {
          if (!disposed) landscapeArtifacts.value = result.artifacts
        }).catch(() => { if (!disposed) landscapeError.value = '无法读取景观分析成果。' })
        try {
          const check = await getCatalogRecovery()
          if (!disposed) recovery.value = check.jobs
        } catch {
          if (!disposed) recoveryError.value = '无法检查未完成任务；请刷新目录或检查后端。'
        }
      }
    }
  }
  catch (cause) { if (!disposed && !probe.signal.aborted) error.value = cause instanceof Error ? cause.message : '无法读取空间目录' }
  finally { if (!disposed && !probe.signal.aborted) loading.value = false }
}
async function create() {
  loading.value = true
  error.value = ''
  try { await createCatalog(); if (!disposed) await refresh() }
  catch (cause) { if (!disposed) error.value = cause instanceof Error ? cause.message : '无法创建空间目录' }
  finally { if (!disposed) loading.value = false }
}
async function checkFiles() {
  if (reconciliationLoading.value) return
  const version = ++reconciliationVersion
  reconciliationLoading.value = true
  reconciliationError.value = ''
  reconciliation.value = null
  try { const result = await getCatalogReconciliation(); if (!disposed && version === reconciliationVersion) reconciliation.value = result.reconciliation }
  catch (cause) { if (!disposed && version === reconciliationVersion) reconciliationError.value = cause instanceof Error ? cause.message : '无法检查本地文件' }
  finally { if (!disposed && version === reconciliationVersion) reconciliationLoading.value = false }
}
async function showProductDetails(id: string) {
  linkMessage.value = ''
  if (productDetailId.value === id) {
    productRequestVersion++; verifyRequestVersion++
    productDetailId.value = null; productDetail.value = null; productVerification.value = null
    productDetailError.value = ''; productDetailLoading.value = false; productVerifyLoading.value = false
    return
  }
  const version = ++productRequestVersion
  verifyRequestVersion++
  productDetailId.value = id; productDetail.value = null; productVerification.value = null
  productDetailError.value = ''; productDetailLoading.value = true; productVerifyLoading.value = false
  try {
    const result = await getCatalogProduct(id)
    if (!disposed && version === productRequestVersion) productDetail.value = result.dependencies
  } catch (cause) {
    if (!disposed && version === productRequestVersion) productDetailError.value = cause instanceof Error ? cause.message : '无法读取产品详情'
  } finally { if (!disposed && version === productRequestVersion) productDetailLoading.value = false }
}
async function verifyProduct(id: string) {
  if (productVerifyLoading.value) return
  const version = ++verifyRequestVersion
  productVerification.value = null; productVerifyLoading.value = true
  try {
    const result = await verifyCatalogProduct(id)
    if (!disposed && version === verifyRequestVersion && productDetailId.value === id) {
      productVerification.value = { valid: result.valid, message: result.message,
        vertex_count: result.verification?.vertex_count, triangle_count: result.verification?.triangle_count }
    }
  } catch (cause) {
    if (!disposed && version === verifyRequestVersion && productDetailId.value === id) {
      productVerification.value = { valid: false, message: cause instanceof Error ? cause.message : '产品校验失败' }
    }
  } finally { if (!disposed && version === verifyRequestVersion) productVerifyLoading.value = false }
}
async function showJobEvents(id: string) {
  if (jobDetailId.value === id) {
    jobRequestVersion++
    jobDetailId.value = null; jobEvents.value = []; jobEventsError.value = ''; jobEventsLoading.value = false
    return
  }
  const version = ++jobRequestVersion
  jobDetailId.value = id; jobEvents.value = []; jobEventsError.value = ''; jobEventsLoading.value = true
  try { const result = await getCatalogJobEvents(id); if (!disposed && version === jobRequestVersion) jobEvents.value = result.events }
  catch (cause) { if (!disposed && version === jobRequestVersion) jobEventsError.value = cause instanceof Error ? cause.message : '无法读取任务事件' }
  finally { if (!disposed && version === jobRequestVersion) jobEventsLoading.value = false }
}
async function runVerificationJob(id: string) {
  if (jobRunLoading.value) return
  jobRunLoading.value = true
  jobRunMessage.value = '正在执行本地产品核验…'
  try {
    const result = await runProductVerificationJob(id)
    if (disposed) return
    await refresh()
    if (!disposed) jobRunMessage.value = result.job.status === 'succeeded' ? '产品核验任务已完成，记录保存在本地。' : `产品核验未通过：${result.job.error_message || '请查看任务事件。'}`
  } catch (cause) { if (!disposed) jobRunMessage.value = cause instanceof Error ? cause.message : '产品核验任务失败。' }
  finally { if (!disposed) jobRunLoading.value = false }
}
function canRetryVerification(job: CatalogJob) {
  if (!['pending', 'running', 'failed', 'cancelled'].includes(job.status)) return false
  try { return JSON.parse(job.parameters_json).kind === 'verify_existing_mesh' } catch { return false }
}
function canRetryGrid(job: CatalogJob) {
  if (job.status !== 'failed') return false
  try {
    const parameters = JSON.parse(job.parameters_json)
    return parameters.kind === 'build_dem_grid' && parameters.grid_mode === 'chunked'
  } catch { return false }
}
async function retryGrid(id: string) {
  if (jobRunLoading.value || !window.confirm('确认创建新的分块任务？原任务和分块将保留。')) return
  jobRunLoading.value = true
  try {
    const result = await retryChunkedGrid(id)
    if (disposed) return
    await refresh()
    if (!disposed) jobRunMessage.value = `已提交新任务 ${result.job_id}。请刷新目录查看实际处理结果。`
  } catch (cause) {
    if (!disposed) jobRunMessage.value = cause instanceof Error ? cause.message : '无法重试分块任务。'
  } finally { if (!disposed) jobRunLoading.value = false }
}
async function retryVerificationJob(id: string) {
  if (jobRunLoading.value) return
  jobRunLoading.value = true; jobRunMessage.value = '正在创建并执行新的核验任务，原记录保留…'
  try {
    const result = await retryProductVerificationJob(id)
    if (disposed) return
    await refresh()
    if (!disposed) jobRunMessage.value = result.job.status === 'succeeded' ? '重试核验已完成；原任务记录已保留。' : `重试核验未通过：${result.job.error_message || '请查看任务事件。'}`
  } catch (cause) { if (!disposed) jobRunMessage.value = cause instanceof Error ? cause.message : '重试核验失败。' }
  finally { if (!disposed) jobRunLoading.value = false }
}
async function saveRoute() {
  const id = currentTrack.currentTrackId.value
  if (!id || routeLoading.value) return
  routeLoading.value = true; routeMessage.value = '正在保存当前路线到本机…'
  try {
    const result = await saveCurrentRoute(id)
    if (disposed) return
    await refresh()
    if (!disposed) routeMessage.value = result.message + (result.omitted_segments ? ` ${result.omitted_segments} 个空段或单点段保留在 GPX 副本中，但不显示为线图层。` : '')
  } catch (cause) { if (!disposed) routeMessage.value = cause instanceof Error ? cause.message : '保存路线失败。' }
  finally { if (!disposed) routeLoading.value = false }
}
async function openRoute(id: string) {
  if (routeLoading.value) return
  routeLoading.value = true; routeMessage.value = '正在读取本机路线…'
  try {
    const result = await loadSavedRoute(id)
    if (disposed) return
    await currentTrack.load(result.track_id)
    if (!disposed) routeMessage.value = currentTrack.error.value || result.message
  } catch (cause) { if (!disposed) routeMessage.value = cause instanceof Error ? cause.message : '读取路线失败。' }
  finally { if (!disposed) routeLoading.value = false }
}
async function linkProduct(productId: string) {
  const trackId = currentTrack.currentTrackId.value
  if (!trackId || routeLoading.value) return
  routeLoading.value = true; linkMessage.value = '正在检查覆盖并关联已保存路线…'
  try {
    const result = await linkCurrentRouteProduct(trackId, productId)
    if (disposed) return
    linkMessage.value = result.message
    const detail = await getCatalogProduct(productId)
    if (!disposed && productDetailId.value === productId) productDetail.value = detail.dependencies
  } catch (cause) { if (!disposed) linkMessage.value = cause instanceof Error ? cause.message : '关联路线失败。' }
  finally { if (!disposed) routeLoading.value = false }
}
onMounted(() => { void refresh() })
onBeforeUnmount(() => { disposed = true; catalogProbe?.abort() })
</script>

<template>
  <section
    class="catalog-summary"
    aria-label="三维数据目录"
  >
    <h3>三维数据目录</h3>
    <p v-if="loading">
      正在读取本地目录…
    </p>
    <p
      v-else-if="error"
      role="alert"
    >
      {{ error }}
    </p>
    <template v-else-if="status">
      <p v-if="status.available">
        本地空间目录已创建，已登记 {{ status.dem_count }} 个 DEM 数据集。
      </p>
      <p v-else>
        {{ status.message }}
      </p>
      <ul
        v-if="datasets.length"
        class="dataset-list"
      >
        <li
          v-for="dataset in datasets"
          :key="dataset.dataset_id"
        >
          <strong>{{ dataset.display_name || dataset.source_name }}</strong>
          <span>来源：{{ dataset.source_name }} · 标称分辨率约 {{ dataset.resolution_m }} m</span>
          <span>坐标系：{{ dataset.horizontal_crs }} · 高程基准：{{ dataset.vertical_datum }}</span>
          <span>许可：{{ dataset.license }}</span>
          <span>版本：{{ dataset.source_version || '未记录' }} · 获取日期：{{ dataset.acquired_on || '未记录' }}</span>
          <span>NoData：{{ dataset.nodata ?? '未记录' }} · 有效像元：{{ dataset.valid_ratio === null ? '未记录' : `${(dataset.valid_ratio * 100).toFixed(1)}%` }}</span>
          <span v-if="dataset.attribution">署名：{{ dataset.attribution }}</span>
          <span v-if="dataset.restrictions">限制：{{ dataset.restrictions }}</span>
        </li>
      </ul>
      <h4>地形产品</h4>
      <ul
        v-if="products.length"
        class="dataset-list"
      >
        <li
          v-for="product in products"
          :key="product.product_id"
        >
          <strong>{{ product.product_id }} · {{ product.product_version }}</strong>
          <span>状态：{{ product.status }} · {{ product.format }}</span>
          <span>{{ product.horizontal_crs }} · {{ product.vertical_datum }}</span>
          <span>SHA256：{{ product.sha256 }}</span>
          <button
            type="button"
            :aria-expanded="productDetailId === product.product_id"
            @click="showProductDetails(product.product_id)"
          >
            {{ productDetailId === product.product_id ? '收起产品详情' : '查看产品详情与校验' }}
          </button>
          <template v-if="productDetailId === product.product_id">
            <span v-if="productDetailLoading">正在读取产品详情…</span>
            <span
              v-else-if="productDetailError"
              role="alert"
            >{{ productDetailError }}</span>
            <template v-else-if="productDetail">
              <span>数据集标识：{{ product.dataset_id }} · 分辨率：{{ product.resolution_m ?? '未知' }} m</span>
              <span>依赖：路线 {{ productDetail.routes }}、后续产品 {{ productDetail.children }}、任务 {{ productDetail.jobs }}</span>
              <button
                type="button"
                :disabled="productVerifyLoading"
                @click="verifyProduct(product.product_id)"
              >
                {{ productVerifyLoading ? '正在核验…' : '核验源数据、产品与清单' }}
              </button>
              <button
                type="button"
                :disabled="jobRunLoading"
                @click="runVerificationJob(product.product_id)"
              >
                {{ jobRunLoading ? '正在执行核验任务…' : '执行并记录核验任务' }}
              </button>
              <button
                type="button"
                :disabled="routeLoading || !currentTrack.currentTrackId.value"
                @click="linkProduct(product.product_id)"
              >
                关联当前已保存路线
              </button>
              <span
                v-if="linkMessage"
                aria-live="polite"
              >{{ linkMessage }}</span>
              <span
                v-if="productVerification"
                aria-live="polite"
              >
                {{ productVerification.valid ? `核验通过：${productVerification.vertex_count} 顶点 / ${productVerification.triangle_count} 三角形。` : `核验未通过：${productVerification.message || '产品不可用'}` }}
              </span>
            </template>
          </template>
        </li>
      </ul>
      <p v-else>
        尚无已登记地形产品。
      </p>
      <h4>TIN 登记</h4>
      <p v-if="!tins.length">
        尚无 TIN 目录登记；独立 TIN 数据可能仍可用。
      </p>
      <ul
        v-else
        class="dataset-list"
      >
        <li
          v-for="tin in tins"
          :key="tin.tin_id"
        >
          {{ tin.tin_id }} · {{ tin.vertex_count }} 顶点 / {{ tin.triangle_count }} 三角形 · {{ tin.vertical_datum }}
        </li>
      </ul>
      <h4>处理任务</h4>
      <p
        v-if="recoveryError"
        role="alert"
      >
        {{ recoveryError }}
      </p>
      <p
        v-if="jobRunMessage"
        aria-live="polite"
      >
        {{ jobRunMessage }}
      </p>
      <p v-if="!jobs.length">
        暂无已登记处理任务。
      </p>
      <ul
        v-else
        class="dataset-list"
      >
        <li
          v-for="job in jobs"
          :key="job.job_id"
        >
          <span>{{ job.job_id }} · {{ job.status }} · {{ job.progress ?? 0 }}%</span>
          <span v-if="recovery.find(item => item.job_id === job.job_id)">
            恢复检查：{{ recovery.find(item => item.job_id === job.job_id)?.message }}
          </span>
          <span v-if="job.error_message">{{ job.error_message }}</span>
          <span v-if="job.output_product_id">输出产品：{{ job.output_product_id }}</span>
          <button
            v-if="canRetryVerification(job)"
            type="button"
            :disabled="jobRunLoading"
            @click="retryVerificationJob(job.job_id)"
          >
            重试核验（保留原记录）
          </button>
          <button
            v-if="canRetryGrid(job)"
            type="button"
            :disabled="jobRunLoading"
            @click="retryGrid(job.job_id)"
          >
            重试分块生成
          </button>
          <button
            type="button"
            :aria-expanded="jobDetailId === job.job_id"
            @click="showJobEvents(job.job_id)"
          >
            {{ jobDetailId === job.job_id ? '收起任务事件' : '查看任务事件' }}
          </button>
          <template v-if="jobDetailId === job.job_id">
            <span v-if="jobEventsLoading">正在读取任务事件…</span>
            <span
              v-else-if="jobEventsError"
              role="alert"
            >{{ jobEventsError }}</span>
            <span v-else-if="!jobEvents.length">暂无任务事件。</span>
            <span
              v-for="(event, index) in jobEvents"
              v-else
              :key="`${event.occurred_at}-${index}`"
            >{{ event.occurred_at }} · {{ event.action }}</span>
          </template>
        </li>
      </ul>
      <h4>本地路线</h4>
      <p>仅在点击保存后，将原始 GPX 副本与分段几何保存在本机；不会上传。</p>
      <button
        type="button"
        :disabled="routeLoading || !currentTrack.currentTrackId.value"
        @click="saveRoute"
      >
        保存当前路线到本机
      </button>
      <p
        v-if="routeMessage"
        aria-live="polite"
      >
        {{ routeMessage }}
      </p>
      <p v-if="!savedRoutes.length">
        尚未保存路线。
      </p>
      <ul
        v-else
        class="dataset-list"
      >
        <li
          v-for="route in savedRoutes"
          :key="route.route_id"
        >
          <span>{{ route.name }} · {{ route.point_count }} 点 / {{ route.segment_count }} 段 · 本地私人数据</span>
          <button
            type="button"
            :disabled="routeLoading"
            @click="openRoute(route.route_id)"
          >
            读取此路线
          </button>
        </li>
      </ul>
      <p>更多恢复与管理功能仍在开发中。</p>
      <h4>景观分析成果</h4>
      <p v-if="landscapeError">
        {{ landscapeError }}
      </p>
      <p v-else-if="!landscapeArtifacts.length">
        尚无已保存的景观分析成果。
      </p>
      <ul
        v-else
        class="dataset-list"
      >
        <li
          v-for="artifact in landscapeArtifacts"
          :key="artifact.artifact_id"
        >
          <span>{{ { terrain: '地形因子', viewshed: '视域', corridor: '路线周边统计' }[artifact.kind] || artifact.kind }} · {{ artifact.created_at }} · {{ artifact.status === 'ready' ? '核验通过' : '缺失或校验失败' }}</span>
          <a
            v-if="artifact.status === 'ready'"
            :href="landscapeArtifactUrl(artifact.artifact_id)"
          >下载本机成果</a>
        </li>
      </ul>
      <h4>缓存索引</h4>
      <button
        type="button"
        :disabled="cacheLoading"
        @click="inspectCache"
      >
        检查缓存索引
      </button>
      <p v-if="cacheCounts">
        被引用 {{ cacheCounts.referenced }}，未引用 {{ cacheCounts.unreferenced }}，待检查 {{ cacheCounts.needs_review }}。这里只管理索引，不删除源数据和地形产品。
      </p>
      <ul
        v-if="cacheCounts"
        class="dataset-list"
      >
        <li
          v-for="item in cacheItems"
          :key="item.index_id"
        >
          <label>
            <input
              v-model="cacheSelection"
              type="checkbox"
              :value="item.index_id"
              :disabled="item.status !== 'unreferenced' || !item.sha256 || cacheLoading"
            >
            {{ item.index_id }} · {{ item.status === 'referenced' ? '受引用保护' : item.status === 'unreferenced' ? '未引用' : '待检查' }}
          </label>
        </li>
      </ul>
      <button
        v-if="cacheCounts"
        type="button"
        :disabled="cacheLoading || !cacheSelection.length"
        @click="cleanupCache"
      >
        清理选中的未引用索引
      </button>
      <p
        v-if="cacheMessage"
        aria-live="polite"
      >
        {{ cacheMessage }}
      </p>
      <button
        v-if="status.available"
        type="button"
        :disabled="reconciliationLoading"
        @click="checkFiles"
      >
        {{ reconciliationLoading ? '正在检查文件…' : '检查文件一致性' }}
      </button>
      <p
        v-if="reconciliation"
        aria-live="polite"
      >
        缺失 {{ reconciliation.missing.length }}，哈希异常 {{ reconciliation.hash_mismatch.length }}，未登记文件 {{ reconciliation.unregistered.length }}；清单缺失 {{ reconciliation.manifest_missing.length }}，清单异常 {{ reconciliation.manifest_invalid.length }}，孤立清单 {{ reconciliation.manifest_orphan.length }}。检查不会删除或修复文件。
      </p>
      <p
        v-if="reconciliationError"
        role="alert"
      >
        {{ reconciliationError }}
      </p>
      <button
        v-if="!status.available"
        type="button"
        @click="create"
      >
        创建本地目录
      </button>
    </template>
    <button
      type="button"
      :disabled="loading"
      @click="refresh"
    >
      刷新目录状态
    </button>
  </section>
</template>

<style scoped>
.catalog-summary{margin-top:18px;padding-top:14px;border-top:1px solid #d5e1d8}.catalog-summary h3{margin:0}.catalog-summary p{font-size:13px;line-height:1.6;overflow-wrap:anywhere}.catalog-summary button{margin:4px 8px 4px 0}.dataset-list{padding:0;list-style:none}.dataset-list li{display:grid;gap:4px;margin:10px 0;font-size:12px;overflow-wrap:anywhere}
</style>
