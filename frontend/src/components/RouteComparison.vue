<script setup lang="ts">
import { computed } from 'vue'
import type { LocalRoute, ProfilePoint } from '../api'
import { comparisonDifference, comparisonSlots, type createRouteComparison } from '../routeComparison'

const props = defineProps<{ comparison: ReturnType<typeof createRouteComparison>; currentRoute: LocalRoute | null; backLabel: string }>()
defineEmits<{ back: [] }>()
const { slots, select, clear, clearAll, useCurrentAsA } = props.comparison
const hasSelection = computed(() => comparisonSlots.some(id => slots[id].status !== 'empty'))

const metrics = [
  { key: 'distance_m', label: '水平里程', unit: 'km', diffUnit: 'km', divisor: 1000, digits: 2 },
  { key: 'ascent_m', label: '累计爬升', unit: 'm', diffUnit: 'm', divisor: 1, digits: 0 },
  { key: 'descent_m', label: '累计下降', unit: 'm', diffUnit: 'm', divisor: 1, digits: 0 },
  { key: 'max_elevation_m', label: '最高海拔', unit: 'm', diffUnit: 'm', divisor: 1, digits: 0, extreme: 'highest_point' },
  { key: 'min_elevation_m', label: '最低海拔', unit: 'm', diffUnit: 'm', divisor: 1, digits: 0, extreme: 'lowest_point' },
  { key: 'elevation_coverage_pct', label: '高程数据覆盖率', unit: '%', diffUnit: '百分点', divisor: 1, digits: 2 },
] as const

const ready = computed(() => slots.A.status === 'ready' && slots.B.status === 'ready')
const rows = computed(() => {
  const a = slots.A.status === 'ready' ? slots.A.summary : null
  const b = slots.B.status === 'ready' ? slots.B.summary : null
  return metrics.map(metric => {
    const left = a?.[metric.key] ?? null
    const right = b?.[metric.key] ?? null
    return {
      ...metric, left, right, difference: comparisonDifference(left, right),
      leftPoint: 'extreme' in metric ? a?.[metric.extreme] : undefined,
      rightPoint: 'extreme' in metric ? b?.[metric.extreme] : undefined,
    }
  })
})

function chooseFile(id: string, event: Event) {
  const input = event.currentTarget as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (file) void select(id, file)
}

function format(value: number | null, unit: string, divisor: number, digits: number, signed = false) {
  if (value === null || !Number.isFinite(value)) return '—'
  const rounded = Number((value / divisor).toFixed(digits)) || 0
  return `${signed && rounded > 0 ? '+' : ''}${rounded.toFixed(digits)}${unit === '%' ? '' : ' '}${unit}`
}

function differenceSign(value: number | null, divisor: number, digits: number) {
  if (value === null) return 'missing'
  const rounded = Number((value / divisor).toFixed(digits))
  return rounded > 0 ? 'positive' : rounded < 0 ? 'negative' : 'zero'
}

function location(point: ProfilePoint) {
  return `第 ${point.segment_index + 1} 段 · ${(point.distance_m / 1000).toFixed(3)} km`
}
</script>

<template>
  <main
    class="comparison-workspace"
    aria-labelledby="comparison-title"
  >
    <header class="comparison-heading">
      <div>
        <h2 id="comparison-title">
          双路线对比
        </h2>
        <p>比较两条本地路线的里程与高程。切换页面时保留对比，刷新后需重新选择。</p>
      </div>
      <div class="slot-actions">
        <button
          type="button"
          :disabled="!hasSelection"
          @click="clearAll"
        >
          清空对比
        </button>
        <button
          type="button"
          @click="$emit('back')"
        >
          {{ backLabel }}
        </button>
      </div>
    </header>

    <div class="comparison-slots">
      <section
        v-for="id in comparisonSlots"
        :key="id"
        class="comparison-slot"
        :data-slot="id"
        :aria-labelledby="`comparison-slot-${id}`"
      >
        <h3 :id="`comparison-slot-${id}`">
          路线 {{ id }}
        </h3>
        <div
          class="slot-status"
          aria-live="polite"
        >
          <p v-if="slots[id].status === 'empty'">
            尚未选择 GPX
          </p>
          <template v-else>
            <p class="slot-route-name">
              {{ slots[id].status === 'ready' ? slots[id].summary.name || slots[id].fileName : slots[id].fileName }}
            </p>
            <p v-if="slots[id].status === 'ready' && slots[id].summary.name && slots[id].summary.name !== slots[id].fileName">
              {{ slots[id].fileName || '来自当前路线' }}
            </p>
            <p v-if="slots[id].status === 'loading'">
              正在分析 GPX…
            </p>
            <p
              v-else-if="slots[id].status === 'error'"
              class="slot-error"
            >
              {{ slots[id].message }}
            </p>
            <p v-else>
              {{ slots[id].summary.segment_count }} 段轨迹 · {{ slots[id].summary.point_count }} 个有效坐标点
              <span v-if="!slots[id].summary.highest_point"> · 暂无有效高程数据</span>
            </p>
          </template>
        </div>
        <div class="slot-actions">
          <label class="slot-picker">
            <input
              class="visually-hidden"
              type="file"
              accept=".gpx,.gpx+xml"
              :aria-label="`选择路线 ${id} 的 GPX 文件`"
              @change="chooseFile(id, $event)"
            >
            <span>{{ slots[id].status === 'empty' ? '选择 GPX' : '更换 GPX' }}</span>
          </label>
          <button
            v-if="id === 'A' && currentRoute"
            type="button"
            @click="useCurrentAsA(currentRoute)"
          >
            {{ slots.A.status === 'empty' ? '使用当前路线' : '用当前路线替换 A' }}
          </button>
          <button
            v-if="slots[id].status !== 'empty'"
            type="button"
            :aria-label="`清空路线 ${id}`"
            @click="clear(id)"
          >
            清空
          </button>
        </div>
        <details
          v-if="slots[id].status === 'ready' && slots[id].summary.warnings.length"
          class="slot-warnings"
        >
          <summary>数据质量提示</summary>
          <ul>
            <li
              v-for="warning in slots[id].summary.warnings"
              :key="warning"
            >
              {{ warning }}
            </li>
          </ul>
        </details>
      </section>
    </div>

    <section
      class="comparison-results"
      aria-labelledby="comparison-results-title"
    >
      <div class="results-heading">
        <h3 id="comparison-results-title">
          路线指标
        </h3>
        <p role="status">
          {{ ready ? '两条路线已就绪' : '等待两条路线就绪后计算差值' }}
        </p>
      </div>
      <table class="comparison-table">
        <thead>
          <tr>
            <th scope="col">
              指标
            </th>
            <th scope="col">
              路线 A
            </th>
            <th scope="col">
              路线 B
            </th>
            <th scope="col">
              差值 B−A
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in rows"
            :key="row.key"
            :data-metric="row.key"
          >
            <th scope="row">
              {{ row.label }}
            </th>
            <td>
              {{ format(row.left, row.unit, row.divisor, row.digits) }}
              <small v-if="row.leftPoint">{{ location(row.leftPoint) }}</small>
            </td>
            <td>
              {{ format(row.right, row.unit, row.divisor, row.digits) }}
              <small v-if="row.rightPoint">{{ location(row.rightPoint) }}</small>
            </td>
            <td
              class="delta"
              :data-sign="differenceSign(row.difference, row.divisor, row.digits)"
            >
              {{ format(row.difference, row.diffUnit, row.divisor, row.digits, true) }}
            </td>
          </tr>
        </tbody>
      </table>
      <p class="comparison-method">
        里程按 WGS84 椭球分段计算。高程来自 GPX，按 20 m 采样并逐段平滑。高程覆盖率为剖面有效高程样点的比例，差值以百分点表示。<span class="missing-note">— 表示数据不足。</span>
      </p>
    </section>
  </main>
</template>

<style scoped>
.comparison-workspace { max-width: 1200px; margin: 0 auto; padding: 24px clamp(16px, 4vw, 52px) 38px; }
.comparison-heading, .results-heading { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px 24px; }
.comparison-heading { margin-bottom: 16px; }
.comparison-heading h2 { font-size: 28px; margin: 0 0 3px; }
.comparison-heading p, .results-heading p, .slot-status p, .comparison-method { color: var(--muted); margin: 0; }
.comparison-slots { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-bottom: 16px; }
.comparison-slot { min-width: 0; background: var(--paper); border: 1px solid var(--line); border-top: 3px solid #39795f; border-radius: 12px; padding: 12px 16px; }
.comparison-slot[data-slot="B"] { border-top-color: #926237; }
.comparison-slot h3, .results-heading h3 { font-size: 17px; margin: 0; }
.slot-status { min-height: 3.25em; margin: 5px 0 8px; overflow-wrap: anywhere; }
.slot-status .slot-route-name { color: var(--ink); font-weight: 650; }
.slot-status .slot-error { color: #94452e; }
.slot-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.slot-picker { position: relative; display: inline-flex; cursor: pointer; align-items: center; min-height: 44px; padding: 8px 14px; border-radius: 9px; color: #fff; background: #315e4c; }
.slot-picker:hover { background: #254a3c; }
.slot-picker:focus-within { outline: 3px solid #39795f; outline-offset: 3px; }
.slot-actions button, .comparison-heading button { min-height: 44px; }
.slot-warnings { color: var(--muted); margin: 10px 0 0; }
.slot-warnings summary { cursor: pointer; }
.slot-warnings ul { margin: 6px 0 0; padding-left: 20px; }
.comparison-results { background: var(--paper); border: 1px solid var(--line); border-radius: 12px; }
.results-heading { padding: 13px 16px; }
.comparison-table { width: 100%; border-collapse: collapse; table-layout: fixed; font-variant-numeric: tabular-nums; }
.comparison-table th, .comparison-table td { text-align: left; padding: 8px 16px; border-top: 1px solid var(--line); overflow-wrap: anywhere; }
.comparison-table thead { background: #eef3ee; }
.comparison-table tbody td { font-weight: 650; }
.comparison-table small { display: block; color: var(--muted); font-weight: 400; }
.comparison-table .delta { color: var(--muted); }
.comparison-table .delta[data-sign="positive"] { color: #2f6651; }
.comparison-table .delta[data-sign="negative"] { color: #894127; }
.comparison-method { border-top: 1px solid var(--line); padding: 10px 16px; }
.missing-note { display: inline-block; }
@media (max-width: 600px) {
  .comparison-slots { grid-template-columns: 1fr; }
  .comparison-table th, .comparison-table td { padding: 8px 6px; }
}
</style>
