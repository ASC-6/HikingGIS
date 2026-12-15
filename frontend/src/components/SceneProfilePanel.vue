<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId } from 'vue'
import type { Analysis, ProfilePoint } from '../api'
import AnalysisChart from './AnalysisChart.vue'
import MetricHelp from './MetricHelp.vue'

const props = defineProps<{
  analysis: Analysis | null
  selected: ProfilePoint | null
  positionNote?: string
}>()
const emit = defineEmits<{
  hover: [point: ProfilePoint]
  select: [point: ProfilePoint]
}>()
// Keep the user's wide-screen choice when the browser enters a shorter
// display or changes zoom. A compact view can still open the profile on demand.
const compact = window.matchMedia('(max-height: 810px), (max-width: 760px)')
const tight = ref(compact.matches)
const wideOpen = ref(true)
const compactOpen = ref(false)
const expanded = computed({
  get: () => tight.value ? compactOpen.value : wideOpen.value,
  set(value: boolean) { (tight.value ? compactOpen : wideOpen).value = value },
})
function adapt() {
  tight.value = compact.matches
  compactOpen.value = false
}
compact.addEventListener('change', adapt)
onBeforeUnmount(() => compact.removeEventListener('change', adapt))
const contentId = useId()
const modes = [
  { key: 'combined', label: '叠加' },
  { key: 'elevation', label: '仅高程' },
  { key: 'slope', label: '仅坡度' },
] as const
const mode = ref<(typeof modes)[number]['key']>('combined')
const showChart = computed(() => expanded.value && !!props.analysis?.profile.length)
const selection = computed(() => {
  const point = props.selected
  if (!point) return []
  return [
    ['里程', `${(point.distance_m / 1000).toFixed(3)} km`],
    ['轨迹段', `第 ${point.segment_index + 1} 段`],
    ['GPS 高程', point.elevation_m === null ? '无数据' : `${point.elevation_m.toFixed(1)} m`],
    ['GPS 坡度', point.slope_pct === null ? '无数据' : `${point.slope_pct.toFixed(1)} %`],
  ]
})

defineExpose({ open: () => { expanded.value = true } })
</script>

<template>
  <section
    class="scene-profile-panel"
    :class="{ 'scene-profile-expanded': showChart }"
    aria-label="路线剖面面板"
  >
    <header class="scene-profile-toolbar">
      <h3>路线剖面</h3>
      <MetricHelp
        label="路线剖面"
        explanation="悬停剖面查看位置；点击剖面可定位三维场景，也可直接点选场景中的路线。"
      />
      <div
        v-if="showChart"
        class="scene-profile-modes"
        role="group"
        aria-label="剖面图表模式"
      >
        <button
          v-for="item in modes"
          :key="item.key"
          type="button"
          :aria-pressed="mode === item.key"
          @click="mode = item.key"
        >
          {{ item.label }}
        </button>
      </div>
      <p
        v-if="!analysis?.profile.length"
        class="scene-profile-empty"
      >
        {{ analysis ? '当前路线没有剖面样点。' : '导入路线后查看剖面。' }}
      </p>
      <button
        v-else
        type="button"
        class="scene-profile-toggle"
        :aria-controls="contentId"
        :aria-expanded="showChart"
        @click="expanded = !expanded"
      >
        {{ showChart ? '收起剖面' : '展开剖面' }}
      </button>
    </header>
    <div
      v-show="showChart"
      :id="contentId"
      class="scene-profile-body"
    >
      <AnalysisChart
        v-if="showChart && analysis"
        compact
        :kind="mode"
        :profile="analysis.profile"
        :distance-km="analysis.distance_m / 1000"
        :selected="selected"
        :highest="analysis.highest_point"
        :lowest="analysis.lowest_point"
        @hover="emit('hover', $event)"
        @select="emit('select', $event)"
      />
      <section
        v-if="selected || positionNote"
        class="scene-profile-selection"
        aria-label="剖面选点属性"
      >
        <template v-if="selected">
          <dl>
            <div
              v-for="[label, value] in selection"
              :key="label"
            >
              <dt>{{ label }}</dt>
              <dd>{{ value }}</dd>
            </div>
          </dl>
        </template>
        <p
          v-if="positionNote"
          :class="{ 'scene-profile-position': selected }"
        >
          {{ positionNote }}
        </p>
      </section>
    </div>
  </section>
</template>

<style scoped>
.scene-profile-panel {
  min-width: 0;
  min-height: 0;
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  padding: 4px 12px 8px;
  border-top: 1px solid var(--line);
  background: var(--paper);
  color: var(--ink);
}
.scene-profile-expanded { flex: none; height: clamp(270px, 33dvh, 336px); }
.scene-profile-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}
.scene-profile-toolbar h3 { margin: 0; font-size: 14px; white-space: nowrap; }
.scene-profile-toolbar .scene-profile-modes {
  display: flex;
  gap: 2px;
  padding: 2px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: #edf2ed;
}
.scene-profile-panel .scene-profile-toolbar button {
  min-height: 34px;
  padding: 4px 10px;
  border-radius: 5px;
  font-size: 13px;
}
.scene-profile-panel .scene-profile-modes button {
  border-color: transparent;
  background: transparent;
}
.scene-profile-panel .scene-profile-modes button[aria-pressed="true"] {
  border-color: #a6bdb0;
  background: #fff;
  color: #245341;
}
.scene-profile-panel button:focus-visible { outline: 2px solid #25664f; outline-offset: 2px; }
.scene-profile-toggle { margin-left: auto; white-space: nowrap; }
.scene-profile-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(168px, 200px);
  gap: 8px;
  min-height: 0;
}
.scene-profile-selection {
  align-self: start;
  margin-top: 8px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: #fff;
  font-size: 13px;
  line-height: 1.45;
}
.scene-profile-selection dl {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 8px;
  margin: 0;
}
.scene-profile-selection dt,
.scene-profile-selection p,
.scene-profile-empty { color: var(--muted); }
.scene-profile-selection dd { margin: 0; font-weight: 600; font-variant-numeric: tabular-nums; }
.scene-profile-selection p,
.scene-profile-empty { margin: 0; font-size: 13px; }
.scene-profile-selection .scene-profile-position {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--line);
}
@media (max-width: 650px) {
  .scene-profile-panel { padding-inline: 8px; }
  .scene-profile-expanded { height: 360px; }
  .scene-profile-toolbar { gap: 6px; flex-wrap: wrap; }
  .scene-profile-body { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(0, 1fr) auto; }
  .scene-profile-selection { margin: 0; padding-block: 4px; }
  .scene-profile-selection dl { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
</style>
