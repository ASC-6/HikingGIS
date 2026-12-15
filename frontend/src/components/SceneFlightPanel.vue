<script setup lang="ts">
import { FLIGHT_HEIGHTS, type FlightHeight, type FlightSpeed } from '../sceneFlight'
import WorkbenchCard from './WorkbenchCard.vue'

defineProps<{ enabled: boolean; playing: boolean; active: boolean; reduced: boolean; distance: number;
  total: number; profileDistance: number; message: string }>()
const height = defineModel<FlightHeight>('height', { required: true })
const speed = defineModel<FlightSpeed>('speed', { required: true })
const perspective = defineModel<'follow' | 'first-person'>('perspective', { required: true })
defineEmits<{ toggle: []; stop: []; next: [mode: 'run' | 'kilometre']; seek: [metres: number] }>()
</script>

<template>
  <WorkbenchCard
    class="scene-flight"
    title="沿线飞行漫游"
    static-section
  >
    <p v-if="!enabled">
      需要有有效贴地路线的本地 DEM。
    </p>
    <p v-else-if="reduced">
      已开启减少动态效果，使用分段或逐公里跳转。
    </p>
    <div class="workbench-actions">
      <template v-if="reduced">
        <button
          type="button"
          :disabled="!enabled"
          @click="$emit('next', 'run')"
        >
          下一段
        </button>
        <button
          type="button"
          :disabled="!enabled"
          @click="$emit('next', 'kilometre')"
        >
          前进 1 km
        </button>
      </template>
      <button
        v-else
        type="button"
        :disabled="!enabled"
        @click="$emit('toggle')"
      >
        {{ playing ? '暂停飞行' : active ? '继续飞行' : '播放飞行' }}
      </button>
      <button
        type="button"
        :disabled="!active"
        @click="$emit('stop')"
      >
        停止
      </button>
    </div>
    <div
      v-if="enabled"
      class="flight-config"
    >
      <label v-if="!reduced">飞行速度
        <select v-model="speed"><option :value="1">1×（20 m/s）</option><option :value="2">2×（40 m/s）</option><option :value="4">4×（80 m/s）</option></select>
      </label>
      <label>飞行视角
        <select v-model="perspective"><option value="follow">跟随路线</option><option value="first-person">第一人称</option></select>
      </label>
      <label v-if="perspective === 'follow'">飞行高度（距路线地表）
        <select v-model="height">
          <option
            v-for="metres in FLIGHT_HEIGHTS"
            :key="metres"
            :value="metres"
          >
            {{ metres === 80 ? '低' : metres === 150 ? '标准' : '高' }}（{{ metres }} m）
          </option>
        </select>
      </label>
      <label class="flight-progress">路线里程 {{ (profileDistance / 1000).toFixed(3) }} km
        <input
          :value="distance"
          type="range"
          min="0"
          :max="total"
          step="any"
          @input="$emit('seek', Number(($event.target as HTMLInputElement).value))"
        >
      </label>
    </div>
    <p
      v-if="message"
      role="status"
    >
      {{ message }}
    </p>
  </WorkbenchCard>
</template>

<style scoped>
.flight-config { display: grid; gap: 7px; margin-top: 8px; }
.flight-config label { display: grid; gap: 3px; }
.flight-progress input { width: 100%; }
</style>
