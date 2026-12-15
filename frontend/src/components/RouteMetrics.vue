<script setup lang="ts">
import { computed } from 'vue'
import type { Analysis, ProfilePoint } from '../api'
import HikingIntensity from './HikingIntensity.vue'
import { SLOPE_COLORS } from '../chartModel'
const props = defineProps<{ analysis: Analysis }>()
const emit = defineEmits<{ select: [point: ProfilePoint] }>()
const rows = computed(() => {
  const s = props.analysis.slope_summary
  return [{ label: '上坡', threshold: '≥ +5%', length: s.uphill_m, pct: s.uphill_pct, color: SLOPE_COLORS.uphill }, { label: '平路', threshold: '−5% 至 +5%（不含）', length: s.level_m, pct: s.level_pct, color: SLOPE_COLORS.level }, { label: '下坡', threshold: '≤ −5%', length: s.downhill_m, pct: s.downhill_pct, color: SLOPE_COLORS.downhill }]
})
const arcs = computed(() => { let offset = 0; const total = rows.value.reduce((sum, row) => sum + row.length, 0); return rows.value.map(row => { const size = total ? row.length / total * 100 : 0; const arc = { ...row, offset, size }; offset += size; return arc }) })
const metres = (n: number | null) => n === null ? '不可用' : `${Math.round(n).toLocaleString()} m`
const location = (p: ProfilePoint | null) => p ? `${(p.distance_m / 1000).toFixed(2)} km / 第 ${p.segment_index + 1} 段` : '无有效高程样点'
</script>

<template>
  <aside
    class="route-summary"
    aria-label="坡度距离分布与爬升摘要"
  >
    <div class="climb-summary">
      <div><span>累计爬升</span><strong>{{ metres(analysis.ascent_m) }}</strong></div><div><span>累计下降</span><strong>{{ metres(analysis.descent_m) }}</strong></div>
    </div>
    <div class="slope-distribution">
      <div class="slope-ring">
        <svg
          viewBox="0 0 120 120"
          role="img"
          aria-label="按有效坡度水平距离计算的上坡、平路、下坡圆环"
        ><circle
          cx="60"
          cy="60"
          r="47"
          fill="none"
          stroke="#E3E9E5"
          stroke-width="11"
        /><circle
          v-for="arc in arcs"
          :key="arc.label"
          cx="60"
          cy="60"
          r="47"
          fill="none"
          :stroke="arc.color"
          stroke-width="11"
          pathLength="100"
          :stroke-dasharray="`${arc.size} ${100 - arc.size}`"
          :stroke-dashoffset="-arc.offset"
          transform="rotate(-90 60 60)"
        /></svg><div><strong>{{ (analysis.slope_summary.slope_covered_m / 1000).toFixed(2) }}</strong><span>有效 km</span></div>
      </div>
      <table class="slope-table">
        <caption class="visually-hidden">
          三类坡度的水平距离及有效距离占比
        </caption><thead><tr><th>坡度</th><th>距离</th><th>占比</th></tr></thead><tbody>
          <tr
            v-for="row in rows"
            :key="row.label"
          >
            <th :title="row.threshold">
              <i :style="{ background: row.color }" />{{ row.label }}
            </th><td>{{ (row.length / 1000).toFixed(2) }} km</td><td>{{ analysis.slope_summary.slope_covered_m ? `${row.pct.toFixed(1)}%` : '不可用' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p class="coverage-note">
      有效坡度覆盖 {{ analysis.slope_coverage_pct.toFixed(1) }}% <span v-if="analysis.slope_coverage_pct < 100">（缺失区间不算平路）</span>
    </p>
    <div class="extrema-cards">
      <button
        :disabled="!analysis.highest_point"
        :title="`最高点 ${metres(analysis.max_elevation_m)} / ${location(analysis.highest_point)}`"
        @click="analysis.highest_point && emit('select', analysis.highest_point)"
      >
        <i class="high-dot" /><span>最高点 <strong>{{ metres(analysis.max_elevation_m) }}</strong><small>{{ location(analysis.highest_point) }}</small></span>
      </button><button
        :disabled="!analysis.lowest_point"
        :title="`最低点 ${metres(analysis.min_elevation_m)} / ${location(analysis.lowest_point)}`"
        @click="analysis.lowest_point && emit('select', analysis.lowest_point)"
      >
        <i class="low-dot" /><span>最低点 <strong>{{ metres(analysis.min_elevation_m) }}</strong><small>{{ location(analysis.lowest_point) }}</small></span>
      </button>
    </div>
    <HikingIntensity
      :ascent-m="analysis.ascent_m"
      :distance-m="analysis.distance_m"
      :coverage-pct="analysis.elevation_coverage_pct"
    />
  </aside>
</template>
