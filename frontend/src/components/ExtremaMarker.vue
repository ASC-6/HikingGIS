<script setup lang="ts">
import type { ProfilePoint } from '../api'

defineProps<{ label: string; point: ProfilePoint; x: number; y: number; color: string }>()
const emit = defineEmits<{ select: [point: ProfilePoint] }>()
</script>

<template>
  <button
    type="button"
    class="extrema-marker"
    :class="label === '最高点' ? 'extrema-marker-high' : 'extrema-marker-low'"
    :style="{ left: `${x}px`, top: `${y}px`, '--marker-color': color }"
    :aria-label="`定位${label}，详情见图表下方固定信息区`"
    @click.stop="emit('select', point)"
    @pointerdown.stop
  >
    <span aria-hidden="true" />
  </button>
</template>
