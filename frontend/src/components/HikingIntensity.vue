<script setup lang="ts">
import { computed } from 'vue'
import { hikingIntensity, intensityPosition } from '../hikingIntensity'
import MetricHelp from './MetricHelp.vue'
const props = defineProps<{ ascentM: number | null; distanceM: number; coveragePct: number }>()
const intensity = computed(() => hikingIntensity(props.ascentM, props.distanceM))
</script>

<template>
  <section
    class="intensity-card"
    aria-label="徒步强度"
  >
    <h3>
      徒步强度<MetricHelp
        label="徒步强度"
        explanation="根据累计爬升和路线里程计算的强度指数。"
        calculation="依据显示值已舍入，指数以原值计算。高强度段随指数增大渐近右端，无上限。基于 GPS 分析，不代表安全结论。"
      />
    </h3>
    <template v-if="intensity">
      <div class="intensity-value">
        <strong>{{ intensity.index.toFixed(3) }}</strong><span>{{ intensity.level }}</span>
      </div>
      <div
        class="intensity-scale"
        :aria-label="`强度等级色带，当前 ${intensity.index.toFixed(3)}，${intensity.level}`"
      >
        <div
          class="scale-arrow"
          :style="{ left: `${intensityPosition(intensity.index)! * 100}%` }"
          aria-hidden="true"
        />
        <div
          class="scale-bands"
          aria-hidden="true"
        >
          <span /><span /><span />
        </div>
        <div
          class="scale-labels"
          aria-hidden="true"
        >
          <span>轻松</span><span>中等强度</span><span>高强度</span>
        </div>
      </div>
      <p>I = 10 × 累计爬升 {{ intensity.ascentKm.toFixed(3) }} km + 里程 {{ intensity.distanceKm.toFixed(3) }} km</p>
      <p v-if="coveragePct < 100">
        存在缺失高程，指数仅基于当前可用数据。
      </p>
    </template>
    <p v-else>
      强度不可用：缺少有效的累计爬升或路线里程。
    </p>
  </section>
</template>

<style scoped>
.intensity-card{margin-top:6px;padding:10px;background:#edf3ef;border:1px solid #d5e1d8;border-radius:10px;min-width:0}
.intensity-card h3{font-size:14px;margin:0 0 9px}.intensity-value{display:flex;gap:16px;align-items:baseline;flex-wrap:wrap}.intensity-value strong{font-size:26px;font-variant-numeric:tabular-nums}.intensity-value span{font-size:13px;color:#315e4c;font-weight:600}.intensity-card p{font-size:12px;line-height:1.7;margin:6px 0;overflow-wrap:anywhere}.intensity-card small{display:block;font-size:11px;color:#596d63;line-height:1.65}
.intensity-scale{position:relative;padding-top:11px;margin:4px 0}.scale-bands{display:grid;grid-template-columns:repeat(3,1fr);height:8px;overflow:hidden;border-radius:5px}.scale-bands span:nth-child(1){background:#5d9c72}.scale-bands span:nth-child(2){background:#e5ae4a}.scale-bands span:nth-child(3){background:#c9675b}.scale-arrow{position:absolute;top:0;transform:translateX(-50%);width:0;height:0;border-left:5px solid transparent;border-right:5px solid transparent;border-top:8px solid #243a31}.scale-labels{display:grid;grid-template-columns:repeat(3,1fr);font-size:11px;color:#435b4f;text-align:center;margin-top:4px}.scale-ticks{position:relative;height:15px;color:#435b4f;font-size:10px}.scale-ticks span{position:absolute;transform:translateX(-50%)}.scale-ticks span:first-child{left:33.333%}.scale-ticks span:last-child{left:66.667%}
</style>
