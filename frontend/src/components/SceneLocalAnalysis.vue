<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { analyzeLandscapeCorridor, getLandscapeTerrain, type LandscapeCorridor, type LandscapeTerrain } from '../api'
import { cellAt } from '../displayGrid'
import { rasterCanvas } from '../landscapeLayers'
import { sharedAnalysis, verifiedResult, factorBinding, corridorBinding, terrainFields, type TerrainField, type AnalysisContext } from '../analysisSession'
import WorkbenchCard from './WorkbenchCard.vue'
import type { MapKey } from './SceneMapLegend.vue'

export type FactorTexture = Pick<ReturnType<typeof rasterCanvas>, 'canvas' | 'bounds'> & { key: MapKey }
const props = defineProps<{
  dataset: string | null; hash: string | null; track: string | null; chunked: boolean; surface: boolean
  corridorActive: boolean; overlayBusy: boolean
}>()
const emit = defineEmits<{
  factor: [value: FactorTexture | null]
  opacity: [value: number]
  corridor: [value: LandscapeCorridor | null]
  landscape: []
}>()
const source = computed<AnalysisContext | undefined>(() => props.dataset && props.hash && !props.chunked
  ? { dataset: props.dataset, hash: props.hash, track: props.track } : undefined)
const unavailable = computed(() => props.chunked ? '分块地形暂不支持贴图，可在二维核对计算能力。'
  : !source.value ? '需要与当前路线匹配的本地 DEM。在线背景不提供分析高程。'
    : !props.surface ? '请先在图层中显示本地 DEM。' : '')
const field = ref<TerrainField>('slope_deg')
const terrain = shallowRef<LandscapeTerrain>()
const corridor = shallowRef<LandscapeCorridor>()
const terrainNote = ref('')
const corridorNote = ref('')
const readout = ref('')
const showing = ref(false)
const intensity = ref(100)
const width = ref(500)
const presets = [100, 250, 500, 1000]
const pending = ref<'terrain' | 'corridor' | null>(null)
const categories = computed(() => [...(corridor.value?.landcover_statistics.classes ?? [])]
  .filter(c => c.area_m2 > 0).sort((a, b) => b.pct_of_valid - a.pct_of_valid))
let disposed = false
let controller: globalThis.AbortController | undefined
let lastPoint: [number, number] | null = null
function probe(lon: number, lat: number) {
  const data = terrain.value
  if (!showing.value || !data || !props.surface) return
  lastPoint = [lon, lat]
  const cell = cellAt(data.bounds_wgs84, data.width, data.height, lon, lat)
  const value = cell && data.fields[field.value][cell.row][cell.col]
  readout.value = !cell ? '此处在 DEM 范围外' : value == null || !Number.isFinite(value)
    ? field.value === 'aspect_deg' ? '平地或无有效坡向' : '此处邻域无有效数据'
    : value.toFixed(2) + ' ' + terrainFields[field.value].unit
}
function hideFactor() {
  showing.value = false
  readout.value = ''
  lastPoint = null
  emit('factor', null)
}
function paint() {
  const data = terrain.value, ctx = source.value
  if (!data || !ctx) return
  const config = terrainFields[field.value]
  try {
    factorBinding(data, ctx)
    const rows = data.fields[field.value]
    if (!rows.some(row => row.some(v => v !== null && Number.isFinite(v)))) {
      throw new Error(field.value === 'aspect_deg' ? '当前 DEM 为平地或无有效坡向。' : '当前因子无有效像元。')
    }
    const rendered = rasterCanvas(data, rows, field.value, config.unit)
    const key: MapKey = { title: config.title + (field.value === 'aspect_deg' ? ' · 北起顺时针' : ''),
      items: rendered.legend, kind: field.value === 'aspect_deg' ? 'aspect' : 'ramp',
      note: rendered.note }
    emit('factor', { canvas: rendered.canvas, bounds: rendered.bounds, key })
    emit('opacity', intensity.value / 100)
    showing.value = true
    const entry = sharedAnalysis.bind(ctx)
    entry.terrain = data
    entry.field = field.value
    entry.last = 'terrain'
    entry.showField = true
    if (lastPoint) probe(...lastPoint)
  } catch (error) {
    hideFactor()
    sharedAnalysis.bind(ctx).showField = false
    terrainNote.value = error instanceof Error ? error.message : '无法显示地形因子。'
  }
}
function choose(key: TerrainField) {
  field.value = key
  if (terrain.value && !pending.value) {
    terrainNote.value = '已切换同一 DEM 的计算结果。'
    paint()
  }
}
function toggleFactor() {
  if (showing.value) {
    hideFactor()
    if (source.value) sharedAnalysis.bind(source.value).showField = false
    terrainNote.value = '已隐藏。可在当前页面重新显示。'
  } else paint()
}
function showCorridor(data: LandscapeCorridor) {
  if (!source.value) return
  corridorBinding(data, source.value, width.value)
  const entry = sharedAnalysis.bind(source.value)
  entry.width = width.value
  entry.corridor = data
  entry.last = 'corridor'
  entry.showCorridor = true
  corridor.value = data
  emit('corridor', data)
}
function hideCorridor() {
  if (source.value) sharedAnalysis.bind(source.value).showCorridor = false
  emit('corridor', null)
}
function cancel() {
  const operation = pending.value
  controller?.abort()
  controller = undefined
  pending.value = null
  if (!operation) return
  const entry = source.value && sharedAnalysis.match(source.value)
  if (operation === 'terrain') {
    hideFactor()
    terrain.value = undefined
    if (entry) { entry.terrain = undefined; entry.showField = false }
    terrainNote.value = '已取消，不采用迟到的结果。'
  } else {
    corridor.value = undefined
    if (entry) { entry.corridor = undefined; entry.showCorridor = false }
    emit('corridor', null)
    corridorNote.value = '已取消，已清除旧边界和统计。'
  }
}
async function calculate(kind: 'terrain' | 'corridor', restore = false) {
  const ctx = source.value, metres = width.value
  if (disposed || !ctx || pending.value || unavailable.value) return
  if (kind === 'corridor' && (!ctx.track || !Number.isFinite(metres) || metres <= 0 || metres > 1000)) {
    corridorNote.value = '请导入路线，并输入大于 0 且不超过 1000 m 的缓冲宽度。'
    return
  }
  const entry = sharedAnalysis.bind(ctx)
  controller = new globalThis.AbortController()
  const signal = controller.signal
  const live = () => !disposed && !signal.aborted && source.value === ctx && entry === sharedAnalysis.match(ctx)
  pending.value = kind
  try {
    if (kind === 'terrain') {
      terrainNote.value = '正在核验 DEM 并计算地形因子…'
      const reuse = await verifiedResult(entry.terrain, signal)
      if (!live()) return
      if (!reuse && restore) throw new Error('地形来源已变化，请重新计算。')
      const data = reuse ?? await getLandscapeTerrain(ctx.dataset, signal)
      if (!live()) return
      factorBinding(data, ctx)
      terrain.value = data
      terrainNote.value = reuse ? '已复用核验通过的地形因子。' : '同一 DEM 的四项因子已计算，可直接切换。'
      paint()
    } else {
      corridorNote.value = '按轨迹段构建缓冲区，并统计有效分类面积…'
      const reuse = entry.width === metres ? await verifiedResult(entry.corridor, signal) : undefined
      if (!live()) return
      if (!reuse && restore) throw new Error('路线或来源已变化，请重新计算周边统计。')
      const data = reuse ?? await analyzeLandscapeCorridor(ctx.dataset, ctx.track!, metres, signal)
      if (!live() || width.value !== metres) return
      showCorridor(data)
      corridorNote.value = !data.landcover_statistics.available || !data.landcover_statistics.valid_area_m2
        ? 'WorldCover 没有有效分类覆盖，仅显示分段缓冲边界。'
        : (reuse ? '已复用核验通过的周边统计。' : '已按有效分类面积计算比例。') + '重叠缓冲只计一次。'
    }
  } catch (error) {
    if (!live()) return
    const message = error instanceof Error ? error.message : '无法读取当前 DEM 的分析结果。'
    if (kind === 'terrain') {
      hideFactor()
      terrain.value = entry.terrain = undefined
      entry.showField = false
      terrainNote.value = message
    } else {
      hideCorridor()
      corridor.value = entry.corridor = undefined
      corridorNote.value = message
    }
  } finally {
    if (!signal.aborted) { pending.value = null; controller = undefined }
  }
}
let restoring = false
watch(width, () => {
  if (restoring) return
  if (pending.value === 'corridor') cancel()
  const entry = source.value && sharedAnalysis.match(source.value)
  if (entry) { entry.width = width.value; entry.corridor = undefined; entry.showCorridor = false }
  if (corridor.value) {
    corridor.value = undefined
    corridorNote.value = '缓冲距离已更改，请重新计算。'
    emit('corridor', null)
  }
}, { flush: 'sync' })
watch(intensity, value => emit('opacity', value / 100))
watch(source, async ctx => {
  controller?.abort()
  pending.value = null
  hideFactor()
  if (corridor.value) emit('corridor', null)
  terrain.value = corridor.value = undefined
  terrainNote.value = corridorNote.value = ''
  const entry = ctx && sharedAnalysis.bind(ctx)
  restoring = true
  width.value = entry?.width ?? 500
  field.value = entry?.field ?? 'slope_deg'
  restoring = false
  if (!entry) return
  const preferred = entry.last
  if (entry.showField && entry.terrain) await calculate('terrain', true)
  if (disposed || !ctx || ctx !== source.value || sharedAnalysis.match(ctx) !== entry) return
  if (entry.showCorridor && entry.corridor && !props.overlayBusy) await calculate('corridor', true)
  if (!disposed && ctx === source.value) entry.last = preferred
}, { immediate: true })
onBeforeUnmount(() => { disposed = true; controller?.abort() })
defineExpose({ probe, readout, terrain, corridor, field, showing })
</script>

<template>
  <WorkbenchCard
    class="scene-factors"
    title="地形因子"
    static-section
  >
    <p
      v-if="unavailable"
      role="status"
    >
      {{ unavailable }}
    </p>
    <div
      class="factor-list"
      role="group"
      aria-label="地形因子"
    >
      <button
        v-for="(config, key) in terrainFields"
        :key="key"
        type="button"
        :disabled="!!unavailable || !!pending"
        :aria-pressed="field === key"
        @click="choose(key)"
      >
        {{ config.title }}
      </button>
    </div>
    <p class="method">
      {{ field === 'slope_deg' ? '局部坡面倾角，单位为度。' : field === 'aspect_deg' ? '以北为 0°，顺时针，每组 45°。平地无坡向。' : field === 'hillshade' ? '方位角 315°、高度角 45° 的模拟明暗，灰度 0–255。' : '3 × 3 邻域内高程极差，单位为米。' }}
    </p>
    <div class="actions">
      <button
        v-if="pending === 'terrain'"
        type="button"
        @click="cancel"
      >
        取消地形计算
      </button>
      <button
        v-else-if="!terrain"
        class="gis-primary"
        type="button"
        :disabled="!!unavailable || !!pending"
        @click="calculate('terrain')"
      >
        计算并贴地
      </button>
      <button
        v-else
        type="button"
        :disabled="!!unavailable"
        @click="toggleFactor"
      >
        {{ showing ? '隐藏因子' : '显示因子' }}
      </button>
      <button
        v-if="terrain"
        type="button"
        @click="$emit('landscape')"
      >
        二维核对
      </button>
    </div>
    <p role="status">
      {{ terrainNote }}
    </p>
    <template v-if="showing && terrain">
      <label class="factor-alpha">因子不透明度 {{ intensity }}%
        <input
          v-model.number="intensity"
          type="range"
          min="5"
          max="100"
          step="5"
        >
      </label>
      <p class="probe-output">
        {{ readout ? terrainFields[field].title + '  ' + readout : '点击地表读取当前像元' }}
      </p>
      <details>
        <summary>计算来源</summary>
        <p>{{ terrain.source }} · {{ terrain.license }} · {{ terrain.horizontal_crs }} · {{ terrain.width }} × {{ terrain.height }}</p>
        <p>{{ terrain.algorithm }} · DEM {{ terrain.source_sha256.slice(0, 12) }}…</p>
        <p>3 × 3 邻域缺测或边缘保持透明。当前结果仅在内存中，可到景观分析核验后单独保存。</p>
      </details>
    </template>
  </WorkbenchCard>
  <WorkbenchCard
    class="scene-corridor"
    title="路线周边统计"
    static-section
  >
    <p>逐段向两侧缓冲，查看路线附近有哪些地类。范围不代表可视区或安全边界。</p>
    <div
      class="factor-list"
      role="group"
      aria-label="缓冲距离"
    >
      <button
        v-for="m in presets"
        :key="m"
        :aria-pressed="width === m"
        type="button"
        :disabled="!track || !!unavailable"
        @click="width = m"
      >
        {{ m }} m
      </button>
    </div>
    <details>
      <summary>高级设置</summary>
      <label>单侧缓冲宽度（m）
        <input
          v-model.number="width"
          :disabled="!track || !!unavailable"
          type="number"
          min="0.1"
          step="any"
          max="1000"
        >
      </label>
    </details>
    <div class="actions">
      <button
        v-if="pending === 'corridor'"
        type="button"
        @click="cancel"
      >
        取消周边统计
      </button>
      <button
        v-else
        type="button"
        :disabled="!track || !!unavailable || !!pending"
        @click="corridorActive ? hideCorridor() : calculate('corridor')"
      >
        {{ corridorActive ? '隐藏分段边界' : corridor ? '显示分段边界' : '计算路线周边' }}
      </button>
      <button
        v-if="corridor"
        type="button"
        @click="$emit('landscape')"
      >
        二维统计表
      </button>
    </div>
    <p role="status">
      {{ !track ? '先导入分段 GPX 路线。' : corridorNote || unavailable }}
    </p>
    <template v-if="corridor">
      <p>{{ corridor.segment_boundaries?.length ?? 0 }} 段 · 每侧 {{ width }} m · 分类覆盖 {{ corridor.landcover_statistics.coverage_pct.toFixed(1) }}%</p>
      <ul
        v-if="categories.length"
        class="shares"
        aria-label="有效分类面积占比"
      >
        <li
          v-for="item in categories"
          :key="item.code"
        >
          <span>{{ item.name }}</span>
          <span class="bar"><i :style="{ width: item.pct_of_valid + '%', backgroundColor: item.color }" /></span>
          <span>{{ item.pct_of_valid < 0.01 ? '＜0.01' : item.pct_of_valid.toFixed(2) }}%</span>
        </li>
      </ul>
      <p>{{ corridor.landcover?.source }} · {{ corridor.landcover?.license }} · 边界仅贴至有效 DEM。</p>
    </template>
  </WorkbenchCard>
</template>

<style scoped>
.factor-list { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); padding: 3px; background: #eaf1eb; border-radius: 8px; gap: 2px; }
.factor-list button { font: inherit; padding: 5px 2px; font-size: 13px; border: 1px solid transparent; background: transparent; min-height: 34px; }
.factor-list button[aria-pressed=true] { color: #174930; border-color: #a5bfab; background: white; font-weight: 700; }
.actions { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0; }
.method, .scene-corridor p, .scene-factors p { font-size: 13px; line-height: 1.55; margin-block: 6px; }
.probe-output { padding: 7px 9px; border-left: 3px solid #26614c; background: #edf4ef; font-variant-numeric: tabular-nums; }
.factor-alpha { display: grid; gap: 4px; }
.factor-alpha input { accent-color: #26614c; }
details { margin: 8px 0; }
summary { color: #22543f; cursor: pointer; }
.shares { padding: 0; list-style: none; font-size: 13px; font-variant-numeric: tabular-nums; }
.shares li { display: grid; align-items: center; grid-template-columns: 7.25em 1fr 4.8em; gap: 6px; min-height: 24px; }
.shares li span:last-child { text-align: right; }
.bar { background: #e4ece6; }
.bar, .bar i { display: block; height: 7px; border-radius: 2px; }
.bar i { min-width: 1px; border: 1px solid #164a3155; }
</style>
