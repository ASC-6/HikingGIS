<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { sentinelRequest } from '../api'
import EarthSearchCogEntry from './EarthSearchCogEntry.vue'

const emit = defineEmits<{ registered: [] }>()

interface Collection {
  api: string
  collection_id: string
  observation: { title: string; checked_at: string; license: string; item_asset_keys: string[] } | null
}
interface SearchPlan {
  plan_id: string
  max_items_total: number
  request: { collections: string[]; bbox: number[]; datetime: string; limit: number; query: { 'eo:cloud_cover': { lte: number } } }
}
interface Product {
  item_id: string
  collection_id: string
  platform: string | null
  product_level: string
  acquired_at: string
  cloud_cover: number | null
  native_crs: string | null
  coverage_pct: number
  bbox: number[] | null
  footprint_bounds: number[]
  source_license: string | null
  collection_license: string | null
  license_urls: string[]
  source_item_url: string
  already_local: boolean
  assets: Record<string, { band: string | null; media_type: string | null; roles: string[]; gsd: number | null; crs: string | null }>
}
interface SearchResult {
  data_nature: 'fixture' | 'live'
  products: Product[]
  cloud_unknown_products: Product[]
  counts: { received: number; qualified: number; cloud_unknown: number; duplicate: number; excluded: number; invalid: number }
  query: SearchPlan['request']
  requests: { sent_at_utc: string }[]
  cloud_filter: string
  truncated_by_user_limit: boolean
  truncated: boolean
}

const endpoint = '/earth-search'
const collection = ref<Collection | null>(null)
const start = '2026-10-11'
const end = '2026-10-20'
const maxCloud = 20
const plan = ref<SearchPlan | null>(null)
const confirmAOI = ref(false)
const confirmDates = ref(false)
const result = ref<SearchResult | null>(null)
const busy = ref('')
const error = ref('')
let search: globalThis.AbortController | undefined
let activePlan: string | undefined

function resetPlan() {
  plan.value = null
  confirmAOI.value = false
  confirmDates.value = false
}

async function perform(label: string, action: () => Promise<void>) {
  if (busy.value) return
  busy.value = label
  error.value = ''
  try { await action() }
  catch (cause) { if (!search?.signal.aborted) error.value = cause instanceof Error ? cause.message : 'Earth Search 请求失败。' }
  finally { busy.value = '' }
}
function inspectCollection() {
  return perform('正在检查匿名 Collection…', async () => {
    collection.value = await sentinelRequest<Collection>(`${endpoint}/collection/check`, {})
  })
}
function prepare() {
  return perform('正在本机核对查询…', async () => {
    resetPlan()
    plan.value = await sentinelRequest<SearchPlan>(`${endpoint}/search-plan`, { start, end, max_cloud: maxCloud })
  })
}
function discover() {
  if (!plan.value || !confirmAOI.value || !confirmDates.value) return
  const approved = plan.value.plan_id
  return perform('正在匿名查询 Earth Search…', async () => {
    activePlan = approved
    search = new globalThis.AbortController()
    result.value = null
    resetPlan()
    try {
      result.value = await sentinelRequest<SearchResult>(`${endpoint}/search`, {
        plan_id: approved, confirm_aoi: true, confirm_dates: true,
      }, search.signal)
    } finally { activePlan = undefined }
  }).finally(() => { search = undefined })
}
function cancel() {
  if (activePlan) void sentinelRequest(`${endpoint}/search/${activePlan}/cancel`, {}).catch(() => {})
  search?.abort()
}

onMounted(() => {
  void sentinelRequest<Collection>(`${endpoint}/collection`).then(value => { collection.value = value }).catch(() => {})
})
onBeforeUnmount(cancel)
</script>

<template>
  <details
    class="gis-group earth-search-panel"
    open
  >
    <summary>Earth Search · Sentinel‑2 L2A</summary>
    <p>公开匿名目录，无需账号或 Token。</p>
    <button
      type="button"
      :disabled="!!busy"
      @click="inspectCollection"
    >
      检查公开 Collection
    </button>
    <template v-if="collection?.observation">
      <p>{{ collection.observation.title }} · {{ collection.collection_id }}。已读取 Collection 元数据。</p>
      <details>
        <summary>目录信息</summary>
        <p>{{ collection.observation.checked_at }} · 许可字段 {{ collection.observation.license }}</p>
        <p>{{ collection.observation.item_asset_keys.join('、') }}</p>
      </details>
    </template>
    <form @submit.prevent="prepare">
      <fieldset :disabled="!!busy">
        <legend>武功山公开目录查询</legend>
        <label>起始日（UTC）<input
          :value="start"
          type="date"
          readonly
        ></label>
        <label>结束日（UTC）<input
          :value="end"
          type="date"
          readonly
        ></label>
        <label>整景云量上限（%）<input
          :value="maxCloud"
          type="number"
          readonly
        ></label>
        <button type="submit">
          本机核对范围与日期
        </button>
      </fieldset>
    </form>
    <div v-if="plan">
      <p>发送到 Earth Search 的 EPSG:4326 外包矩形（西、南、东、北）为 {{ plan.request.bbox.join(' / ') }}。仅查询元数据。</p>
      <p>{{ plan.request.datetime }} · UTC · 云量 ≤{{ plan.request.query['eo:cloud_cover'].lte }}% · 最多 {{ plan.max_items_total }} 条。</p>
      <label><input
        v-model="confirmAOI"
        type="checkbox"
      >确认外发此公开矩形</label>
      <label><input
        v-model="confirmDates"
        type="checkbox"
      >确认日期与筛选</label>
      <button
        type="button"
        :disabled="!confirmAOI || !confirmDates || !!busy"
        @click="discover"
      >
        确认并查询 Earth Search
      </button>
    </div>
    <p
      v-if="busy"
      role="status"
    >
      {{ busy }}
    </p>
    <button
      v-if="activePlan"
      type="button"
      @click="cancel"
    >
      取消查询
    </button>
    <p
      v-if="error"
      class="gis-error"
      role="alert"
    >
      {{ error }}
    </p>
    <section
      v-if="result"
      class="earth-search-results"
    >
      <h3>Earth Search · {{ result.data_nature === 'live' ? '真实在线目录' : '隔离模拟目录' }}</h3>
      <p>{{ result.query.collections[0] }} · EPSG:4326 {{ result.query.bbox.join(' / ') }}</p>
      <p>{{ result.query.datetime }} · UTC · 云量 ≤20% · 总量上限 40。</p>
      <p>收到 {{ result.counts.received }} 条 · 合格 {{ result.counts.qualified }} · 云量未知 {{ result.counts.cloud_unknown }} · 排除 {{ result.counts.excluded }} · 重复 {{ result.counts.duplicate }} · 无效 {{ result.counts.invalid }}。</p>
      <p>{{ result.requests.length }} 页 · {{ result.cloud_filter === 'local' ? '本机云量筛选' : `服务端 ${result.cloud_filter}，本机复核` }} · {{ result.truncated_by_user_limit ? '达到 40 条，后续结果被截断' : result.truncated ? '分页未完成' : '目录分页结束' }} · {{ result.requests[0]?.sent_at_utc }}。</p>
      <p>仅目录元数据，未读取或下载影像资产。</p>
      <p v-if="result.products.length === 0">
        当前授权条件下未检索到合格 Item。
      </p>
      <details
        v-for="item in result.products"
        :key="item.item_id"
        class="earth-search-item"
      >
        <summary>
          {{ item.item_id }}
          <small>{{ item.acquired_at }} · 云量 {{ item.cloud_cover }}% · 通过</small>
          <small>目录声明 {{ ['blue', 'green', 'red', 'nir', 'scl'].filter(key => key in item.assets).join(' / ') || '主要资产键未提供' }}</small>
        </summary>
        <p>{{ item.collection_id }} · {{ item.product_level }} · {{ item.platform ?? '源元数据未提供平台' }} · {{ item.native_crs ?? '源元数据未提供原生 CRS' }}。</p>
        <p>足迹范围 {{ (item.bbox ?? item.footprint_bounds).join(' / ') }}（EPSG:4326）。{{ item.bbox ? '' : '源元数据未提供 BBOX，显示足迹计算值。' }}教学区覆盖 {{ item.coverage_pct.toFixed(1) }}%。</p>
        <p>{{ item.already_local ? '同一 Item 已在本机登记' : '本机未登记此 Item' }}。目录声明资产 {{ Object.keys(item.assets).length }} 项，尚未读取。</p>
        <p>Item 许可 {{ item.source_license ?? '源元数据未提供' }}。Collection 许可 {{ item.collection_license ?? '源元数据未提供' }}。</p>
        <p>{{ item.source_item_url }}</p>
        <ul>
          <li
            v-for="(asset, key) in item.assets"
            :key="key"
          >
            {{ key }} {{ asset.band || '' }} · {{ asset.roles.join(' / ') || '用途未提供' }} · {{ asset.media_type || '类型未提供' }} · {{ asset.gsd == null ? '分辨率未提供' : `${asset.gsd} m` }} · {{ asset.crs ?? 'CRS 未提供' }}
          </li>
        </ul>
      </details>
      <details v-if="result.cloud_unknown_products.length">
        <summary>云量无法验证，未列为合格候选</summary>
        <p
          v-for="item in result.cloud_unknown_products"
          :key="item.item_id"
        >
          {{ item.item_id }} · {{ item.acquired_at }}
        </p>
      </details>
    </section>
    <EarthSearchCogEntry @registered="emit('registered')" />
  </details>
</template>

<style scoped>
fieldset { display:grid; gap: 8px; border: 1px solid var(--line); }
label { display: block; padding-block: 3px; }
input:not([type=checkbox]) { display: block; width: 100%; }
summary, p { overflow-wrap: anywhere; }
.earth-search-item { border: 1px solid var(--line); border-radius: 6px; padding: 6px; margin-block: 5px; }
.earth-search-item small { display: block; padding-inline-start: 12px; }
.earth-search-results h3 { font-size: 1rem; }
</style>
