<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { init, use, type ECharts } from 'echarts/core'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { LineChart } from 'echarts/charts'
import { CanvasRenderer } from 'echarts/renderers'
import { analyzeLineOfSight, queryTerrainElevation, type LineOfSightResult } from '../api'
import WorkbenchCard from './WorkbenchCard.vue'
import MetricHelp from './MetricHelp.vue'

use([GridComponent, TooltipComponent, LineChart, CanvasRenderer])
const props = defineProps<{ datasetId: string | null; sourceHash: string | null }>()
const emit = defineEmits<{
  mode: [value: 'A' | 'B' | null]
  preview: [points: [number, number, number][]]
  result: [result: LineOfSightResult]
}>()
const phase = ref<'A' | 'B' | null>(null)
const points = shallowRef<[number, number, number][]>([])
const fromHeight = ref<number | string>(1.7)
const toHeight = ref<number | string>(0)
const busy = ref(false)
const message = ref('')
const result = shallowRef<LineOfSightResult | null>(null)
const chartHost = ref<HTMLDivElement | null>(null)
const validHeight = (value: unknown) => typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100
const canCalculate = computed(() =>
  !!props.datasetId && points.value.length === 2 && validHeight(fromHeight.value) && validHeight(toHeight.value) && !busy.value,
)
let request: globalThis.AbortController | undefined
let revision = 0
let chart: ECharts | undefined
let observer: globalThis.ResizeObserver | undefined

function setPhase(next: typeof phase.value) {
  phase.value = next
  emit('mode', next)
}

function cancel() {
  if (!phase.value) return false
  revision++
  setPhase(null)
  busy.value = false
  message.value = '已退出场景选点。'
  return true
}

function clear() {
  request?.abort()
  request = undefined
  revision++
  points.value = []
  result.value = null
  busy.value = false
  message.value = ''
  setPhase(null)
  emit('preview', [])
}

function begin() {
  clear()
  setPhase('A')
  message.value = '请点击场景中的 A 点。'
}

async function pick(lon?: number, lat?: number) {
  const dataset = props.datasetId, step = phase.value
  if (!dataset || !step || busy.value) return
  if (lon === undefined || lat === undefined) { message.value = '无法读取此处位置，请点选有效地表、路线或观景点。'; return }
  const version = ++revision
  busy.value = true
  message.value = `正在查询 ${step} 点高程…`
  try {
    const sample = await queryTerrainElevation(dataset, lon, lat)
    if (version !== revision) return
    if (!sample.valid || sample.elevation_m === null || sample.sha256 !== props.sourceHash) {
      message.value = `${step} 点没有可用的 DEM 高程，请重新选点。`
      return
    }
    points.value = [...points.value, [lon, lat, sample.elevation_m]]
    emit('preview', points.value)
    setPhase(step === 'A' ? 'B' : null)
    message.value = step === 'A' ? '已选 A 点，请继续点击 B 点。' : '已选 A、B 点，可设置端点高度并计算。'
  } catch {
    if (version === revision) message.value = '端点高程查询失败，请检查本地 DEM 后重试。'
  } finally { if (version === revision) busy.value = false }
}

async function calculate() {
  if (!canCalculate.value || !props.datasetId) return
  const [start, end] = points.value
  const dataset = props.datasetId, hash = props.sourceHash
  const version = ++revision
  request?.abort()
  request = new globalThis.AbortController()
  result.value = null
  emit('preview', points.value)
  busy.value = true
  message.value = '正在计算两点通视…'
  try {
    const response = await analyzeLineOfSight({
      dataset_id: dataset,
      from: { longitude: start[0], latitude: start[1], height_offset_m: Number(fromHeight.value) },
      to: { longitude: end[0], latitude: end[1], height_offset_m: Number(toHeight.value) },
      spacing_m: null,
    }, request.signal)
    if (version !== revision) return
    if (response.dataset_id !== dataset || response.source_sha256 !== hash) throw new Error('DEM 已变化，请重新加载地表。')
    result.value = response
    message.value = ''
    emit('result', response)
  } catch (cause) {
    if (version === revision) message.value = cause instanceof Error ? cause.message : '通视计算失败。'
  } finally {
    if (version === revision) { busy.value = false; request = undefined }
  }
}

watch([() => props.datasetId, () => props.sourceHash], clear)
watch([fromHeight, toHeight], () => {
  if (!result.value && !request) return
  request?.abort()
  request = undefined
  revision++
  busy.value = false
  result.value = null
  emit('preview', points.value)
  message.value = '端点高度已更改，请重新计算。'
})
function disposeChart() {
  observer?.disconnect(); observer = undefined
  chart?.dispose(); chart = undefined
}
watch([chartHost, result], ([element, value]) => {
  disposeChart()
  if (!element || !value) return
  chart = init(element)
  chart.setOption({
    animation: false, grid: { top: 22, left: 54, right: 18, bottom: 30 },
    xAxis: { type: 'value', name: 'm', nameGap: 6, max: value.horizontal_distance_m, splitNumber: 3 },
    yAxis: { type: 'value', name: '高程 / m', scale: true, splitNumber: 3 },
    tooltip: { trigger: 'axis', confine: true },
    series: [
      { name: 'DEM 地形', type: 'line', data: value.samples.map(p => [p.distance_m, p.terrain_m]), showSymbol: false, itemStyle: { color: '#577752' }, connectNulls: false },
      { name: '视线', type: 'line', data: value.samples.map(p => [p.distance_m, p.sight_m]), showSymbol: false, itemStyle: { color: '#7b519b' }, lineStyle: { type: 'dashed' } },
    ],
  })
  observer = new globalThis.ResizeObserver(() => chart?.resize())
  observer.observe(element)
}, { flush: 'post' })
onBeforeUnmount(() => { revision++; request?.abort(); disposeChart() })
defineExpose({ pick, cancel })
</script>

<template>
  <WorkbenchCard
    class="scene-los"
    title="两点通视"
    static-section
  >
    <template #help>
      <MetricHelp
        label="两点通视"
        :explanation="result?.limitations || '依据所选 DEM 与两端高度估计地形遮挡；不代表实际通行条件。'"
      />
    </template>
    <p v-if="!datasetId">
      需要匹配的本地 DEM。
    </p>
    <p v-if="phase">
      左键选取 {{ phase }} 点，按 Esc 退出选点。
    </p>
    <div class="workbench-actions">
      <button
        type="button"
        :disabled="!datasetId || busy"
        @click="begin"
      >
        {{ points.length || phase ? '重新选点' : '开始选点' }}
      </button>
      <button
        type="button"
        :disabled="!phase && !points.length"
        @click="clear"
      >
        清除
      </button>
    </div>
    <form
      v-if="datasetId"
      class="los-heights"
      @submit.prevent="calculate"
    >
      <label>观察高度（m）<input
        v-model.number="fromHeight"
        type="number"
        min="0"
        max="100"
        step="any"
        required
      ></label>
      <label>目标高度（m）<input
        v-model.number="toHeight"
        type="number"
        min="0"
        max="100"
        step="any"
        required
      ></label>
      <button
        type="submit"
        :disabled="!canCalculate"
      >
        计算通视
      </button>
    </form>
    <p
      v-if="message"
      role="status"
    >
      {{ message }}
    </p>
    <template v-if="result">
      <p
        class="los-result"
        role="status"
      >
        <strong>{{ result.visible === null ? '无法判断' : result.visible ? '可见' : '不可见' }}</strong>
        · 水平距离 {{ result.horizontal_distance_m.toFixed(1) }} m
        · 端点高差 {{ result.height_difference_m.toFixed(1) }} m
        <span v-if="result.first_obstruction">· 首个遮挡在 {{ result.first_obstruction.distance_m.toFixed(1) }} m</span>
      </p>
      <p>实线为 DEM 地形，虚线为视线。{{ result.vertical_datum }}。</p>
      <div
        ref="chartHost"
        class="los-chart"
        role="img"
        aria-label="通视地形和视线剖面"
      />
    </template>
  </WorkbenchCard>
</template>

<style scoped>
.los-heights { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-top: 10px; }
.los-heights label { display: grid; gap: 4px; min-width: 0; }
.los-heights input { width: 100%; }
.los-heights button { grid-column: 1 / -1; }
.los-chart { height: 150px; }
</style>
