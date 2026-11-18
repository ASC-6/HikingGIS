<script setup lang="ts">
import type { ProfilePoint } from '../api'
import { extremaInfo, extremaLocationNote } from '../extremaInfo'
import MetricHelp from './MetricHelp.vue'

defineProps<{ highest?: ProfilePoint | null; lowest?: ProfilePoint | null }>()
</script>

<template>
  <section
    class="fixed-extrema-details"
    aria-label="路线高低点固定信息"
  >
    <article
      v-for="item in [{ label: '最高点', point: highest, kind: 'high' }, { label: '最低点', point: lowest, kind: 'low' }]"
      :key="item.kind"
      class="fixed-extrema-card"
      :class="`fixed-extrema-${item.kind}`"
      :aria-label="`${item.label}固定详情`"
    >
      <h4>
        <span aria-hidden="true">{{ item.kind === 'high' ? '▲' : '▼' }}</span>{{ item.label }}<MetricHelp
          v-if="item.point"
          :label="item.label"
          explanation="极值位置和高程来源"
          :calculation="extremaLocationNote(item.point)"
        />
      </h4>
      <template v-if="item.point">
        <dl>
          <div
            v-for="[label, value] in extremaInfo(item.point)"
            :key="label"
          >
            <dt>{{ label }}</dt><dd>{{ value }}</dd>
          </div>
        </dl>
      </template>
      <p v-else>
        暂无可用高程极值，无法提供位置详情。
      </p>
    </article>
  </section>
</template>

<style scoped>
.fixed-extrema-details{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:12px 0 10px;min-width:0}
.fixed-extrema-card{min-width:0;padding:12px 14px;border:1px solid #DAE2DB;border-top:3px solid var(--extrema-accent);border-radius:10px;background:#fff;--extrema-accent:#B25C25}
.fixed-extrema-low{--extrema-accent:#34799F}
.fixed-extrema-card h4{display:flex;align-items:center;gap:7px;color:var(--extrema-accent);font-size:14px;margin:0 0 10px}
.fixed-extrema-card h4 span{font-size:12px}
.fixed-extrema-card dl{display:grid;gap:5px;margin:0;font-size:12px;font-variant-numeric:tabular-nums}
.fixed-extrema-card dl>div{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap}
.fixed-extrema-card dt{color:#566862}.fixed-extrema-card dd{margin:0;overflow-wrap:anywhere}
.fixed-extrema-card dl>div:first-child dd{font-weight:650}
.fixed-extrema-card p{font-size:12px;line-height:1.65;color:#566862;margin:10px 0 0;overflow-wrap:anywhere}
@media(max-width:560px){.fixed-extrema-details{grid-template-columns:1fr;gap:10px}.fixed-extrema-card dl{grid-template-columns:1fr 1fr;gap:7px 14px}.fixed-extrema-card dl>div{display:block}.fixed-extrema-card dd{margin-top:3px}}
</style>
