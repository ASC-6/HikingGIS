<script setup lang="ts">
import AnalysisChart from './AnalysisChart.vue'
import { grades, type Stretch } from '../grades'
import { computed, ref, watch, nextTick } from 'vue'
import MetricHelp from './MetricHelp.vue'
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
  if (value === null || !Number.isFinite(value)) return 'missing'
  const rounded = Number((value / divisor).toFixed(digits))
  return rounded > 0 ? 'positive' : rounded < 0 ? 'negative' : 'zero'
}

function location(point: ProfilePoint) {
  return `第 ${point.segment_index + 1} 段 · ${(point.distance_m / 1000).toFixed(3)} km`
}
const threshold = ref(15)
const limit = computed(() => Math.max(5, Math.min(1000, Number(threshold.value) || 15)))
const sides = computed(() => comparisonSlots.map(id => {
  const slot = slots[id]
  if (slot.status !== 'ready') return null
  const { profile = [], timing } = slot.summary
  return { id, profile, timing, g: grades(profile, limit.value) }
}))
type Side = NonNullable<(typeof sides.value)[number]>
const focus = ref<{side:Side; run:Stretch} | null>(null)
watch(sides, () => { focus.value = null })
function show(side:Side,run:Stretch|null) {
  if (!run) return
  focus.value = { side,run }
  void nextTick(() => document.querySelector('.stretch-map')?.scrollIntoView({ block:'center' }))
}
const trace = computed(()=>{
  if (!focus.value) return
  const { side:{profile},run }=focus.value
  const p=profile.find(s=>s.distance_m===run.from && s.segment_index===run.segment)!
  const xy=(s:ProfilePoint)=>[(s.lon-p.lon)*Math.cos(p.lat*Math.PI/180),p.lat-s.lat]
  const selected=(s:ProfilePoint)=>s.segment_index===run.segment && s.distance_m>=run.from && s.distance_m<=run.to
  const line=profile.filter(selected)
  const d=line.reduce((v,s)=>Math.max(v,...xy(s).map(Math.abs)),1e-8)
  const screen=(s:ProfilePoint)=>xy(s).map(v=>100*v/d).join(',')
  const paths=new Map<number,string[]>()
  for(const s of profile){
    if(!paths.has(s.segment_index)) paths.set(s.segment_index,[])
    paths.get(s.segment_index)!.push(screen(s))
  }
  return {paths:[...paths.values()].map(a=>a.join(' ')), line:line.map(screen).join(' '),p}
})
function clock(v:number,signed=false){
  const n=Math.round(Math.abs(v))
  return (n && signed ? (v<0?'−':'+'):'') + [Math.floor(n/3600),Math.floor(n/60)%60,n%60].map(t=>String(t).padStart(2,'0')).join(':')
}
const groups = computed(()=>{
  const [a,b]=sides.value
  const timeOK=!!(a?.timing?.reliable && b?.timing?.reliable && a.timing.version===b.timing.version)
  const gradeOK=!!(a?.g.complete && b?.g.complete)
  function row(label:string,unit:string,get:(s:Side)=>number|null|undefined,ok:boolean,mean=false) {
    const digits=unit==='km'?3:unit==='s'?0:2
    const formatValue=(v:number,signed=false)=>unit==='s'?clock(v,signed):format(v,signed && unit==='%'?'百分点':unit,1,digits,signed)
    const text=(s:Side|null)=>{
      const v=s && get(s)
      if(v!=null) return formatValue(v)
      if(!s) return '—'
      if(unit==='s') return '— 无可靠记录'
      return mean && s.g.valid?'无此类段':'无数据'
    }
    const diff=ok?comparisonDifference(a && (get(a)??null), b && (get(b)??null)):null
    return {label,cells:[text(a),text(b),diff==null?'—':formatValue(diff,true)],sign:differenceSign(diff,1,digits)}
  }
  return [
    {title:'用时 · 时分秒',items:[
      row('首尾记录跨度','s',s=>s.timing?.total,timeOK),
      row('段间间隔（活动未知）','s',s=>s.timing?.gap,timeOK),
      row('已知移动','s',s=>s.timing?.moving,timeOK),
      row('已知停留','s',s=>s.timing?.stopped,timeOK),
      row('有效计时里程覆盖','%',s=>s.timing?.coverage,timeOK),
    ]},
    {title:'坡度 · GPX 高程',items:[
      row('坡度里程覆盖','%',s=>s.g.coverage,gradeOK),
      ...(['up','down'] as const).flatMap(k=>{
        const name=k==='up'?'上':'下'
        return [
          row(name+'坡均值（幅度）','%',s=>s.g[k].mean,gradeOK,true),
          row('陡'+name+'里程','km',s=>s.g.valid?s.g[k].steep/1000:null,gradeOK),
          row('陡'+name+'占有效里程','%',s=>s.g.valid?s.g[k].steep*100/s.g.valid:null,gradeOK),
        ]
      }),
    ]},
  ]
})
function stretch(s:Side,r:Stretch|null){
  const km=(m:number)=>(m/1000).toFixed(3)
  return r?'第 '+(r.segment+1)+' 段 · '+km(r.from)+'–'+km(r.to)+' km · '+r.length.toFixed(1)+' m':
    !s.g.valid?'无数据':s.g.complete?'无':'有效范围内未见'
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
        <p>比较两条本地路线的里程、高程、记录用时与坡度。切换页面时保留对比，刷新后需重新选择。</p>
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
        <div class="comparison-title-group">
          <h3 id="comparison-results-title">
            路线指标
          </h3>
          <MetricHelp
            label="路线指标"
            explanation="差值为路线 B 减路线 A。负值整行浅绿，正值整行浅红，颜色只表示差值方向，不评价好坏；零表示显示精度内无差值；— 表示数据不足。"
            calculation="里程按 WGS84 椭球分段计算；高程来自 GPX，按 20 m 采样并逐段平滑；高程覆盖率为剖面有效高程样点的比例，差值单位为百分点。先用未舍入的原值相减，再按显示精度舍入，因此直接用表内两个显示值相减可能略有差异。"
          />
        </div>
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
            <th
              scope="col"
              class="delta delta-heading"
            >
              差值 B−A
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in rows"
            :key="row.key"
            :data-metric="row.key"
            :data-sign="differenceSign(row.difference, row.divisor, row.digits)"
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
        <tbody
          v-for="group in groups"
          :key="group.title"
        >
          <tr>
            <th
              colspan="4"
              class="sub"
            >
              {{ group.title }}
            </th>
          </tr>
          <tr
            v-for="item in group.items"
            :key="item.label"
            :data-sign="item.sign"
          >
            <th scope="row">
              {{ item.label }}
            </th>
            <td
              v-for="(value,i) in item.cells"
              :key="i"
              :class="{delta:i===2}"
            >
              {{ value }}
            </td>
          </tr>
        </tbody>
      </table>
      <div class="method">
        <template
          v-for="s in sides"
          :key="s?.id"
        >
          <p v-if="s">
            <b>{{ s.id }}</b> {{ s.timing?.reliable?'段内计时可比':'部分记录 · 不比较用时' }}
            · {{ s.timing?.breaks }} 处分段；首尾跨度不等于徒步用时，段间活动未知。
            {{ Object.entries(s.timing?.reasons??{}).map(([k,n])=>k+' × '+n).join('、') }}
            {{ s.g.complete?'':'坡度覆盖不足，未算差值。' }}
          </p>
        </template>
        <label>两条路线共同陡坡阈值 <input
          v-model.number="threshold"
          type="number"
          min="5"
          max="1000"
          step="1"
          @change="threshold=limit"
        > % 仅计幅度大于 {{ limit }}% 的区间</label>
        <details>
          <summary>计算口径与未知区间</summary>
          <p>只用带时区的原始点，段内相邻间隔须在 (0,120] 秒内。速度 ≥ 1 且 ≤ 30 km/h 计移动，低于 1 计停留。高速、长断档、缺失、重复或倒序算未知。日期早于 1980 或晚于当前一天以上不采用。首尾记录跨度只比较轨迹原始的第一点和最后一点，两端可信且末点更晚才显示。段间合计只在所有相邻段端点均有有效顺序时显示。中间有异常时，可以看单条记录的跨度，但不计算两条路线的用时差。计时覆盖按有效边的水平里程计算。</p>
          <p>每段 20 m 采样、5 点中值平滑，取相邻有效区间的末点坡度。≥ 5% 上坡，≤ −5% 下坡，其余为平段。方向均值按该方向水平距离加权，缺高程不计。15% 代表水平 100 m 高差 15 m，与 15° 不同。覆盖不足时只显示已知部分。</p>
        </details>
        <details class="runs">
          <summary>陡段详情 · 最长连续区间</summary>
          <div class="comparison-slots">
            <template
              v-for="s in sides"
              :key="s?.id"
            >
              <div v-if="s">
                <button
                  v-for="k in (['up','down'] as const)"
                  :key="k"
                  :disabled="!s.g[k].longest"
                  @click="show(s,s.g[k].longest)"
                >
                  {{ s.id }} · 陡{{ k==='up'?'上':'下' }} {{ stretch(s,s.g[k].longest) }}
                </button>
              </div>
            </template>
          </div>
          <template v-if="focus && trace">
            <b>路线 {{ focus.side.id }} {{ stretch(focus.side,focus.run) }}</b>
            <div class="stretch-map">
              <svg
                viewBox="-110 -110 220 220"
                role="img"
                aria-label="选中陡段局部地图，北向上"
                fill="none"
              >
                <polyline
                  v-for="(path,i) in trace.paths"
                  :key="i"
                  :points="path"
                  stroke="#638879"
                  stroke-width="2"
                />
                <polyline
                  :points="trace.line"
                  stroke="#c3521e"
                  stroke-width="5"
                />
                <circle
                  r="4"
                  fill="#85350d"
                />
              </svg>
              <AnalysisChart
                kind="elevation"
                compact
                :profile="focus.side.profile"
                :distance-km="focus.side.profile.at(-1)!.distance_m/1000"
                :selected="trace.p"
                :stretch="focus.run"
              />
            </div>
          </template>
        </details>
      </div>
    </section>
  </main>
</template>

<style scoped>
.sub { background:#e7f0ea; color:#2a5846; }
.method { padding:16px; color:#455c52; }
.method p { margin: 0 0 8px; }
.method input { padding:6px; width:84px; border:1px solid #aac1b6; border-radius:6px; }
.method summary { cursor:pointer; padding:10px 0; font-weight:600; }
.runs { border-top:1px solid var(--line); }
.runs button { display:block; margin:6px 0; width:100%; text-align:left; }
.stretch-map { display:grid; grid-template-columns:30% minmax(0,1fr); gap:12px; height:260px; margin-top:8px; }
.stretch-map svg { background:#eef4ee; width:100%; height:250px; }

.comparison-workspace { max-width: 1200px; margin: 0 auto; padding: 24px clamp(16px, 4vw, 52px) 38px; }
.comparison-heading, .results-heading { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px 24px; }
.comparison-heading { margin-bottom: 16px; }
.comparison-heading h2 { font-size: 28px; margin: 0 0 3px; }
.comparison-heading p, .results-heading p, .slot-status p { color: var(--muted); margin: 0; }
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
.comparison-title-group { display: flex; align-items: center; gap: 4px; }
.comparison-table .delta { background: #f0f3f5; border-inline-start: 1px solid #dbe3e8; color: #243f52; font-weight: 750; }
/* Color every cell and keep the signed numeric value as the non-color cue. */
.comparison-table tbody tr[data-sign="negative"] > * { background: #e6f3e9; }
.comparison-table tbody tr[data-sign="positive"] > * { background: #fbe9e8; }
.comparison-table tbody tr[data-sign="negative"] > .delta { color: #24503b; }
.comparison-table tbody tr[data-sign="positive"] > .delta { color: #862c30; }
.comparison-table .delta-heading { background: #e6edf1; }
.comparison-table .delta[data-sign="zero"], .comparison-table .delta[data-sign="missing"] { color: var(--muted); font-weight: 600; }
@media (max-width: 600px) {
  .comparison-slots { grid-template-columns: 1fr; }
  .comparison-table th, .comparison-table td { padding: 8px 6px; }
}
</style>
