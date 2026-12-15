<script setup lang="ts">
import { ref } from 'vue'
import { currentTrack } from '../currentTrack'
import { basemapKey } from '../tiandituKeyStore'
import example from '../samples/rc11-overlap.gpx?raw'

const pending = ref(false)
const message = ref('')
async function openSample() {
  if (currentTrack.loading.value || currentTrack.route.value || pending.value || basemapKey.value) return
  pending.value = true
  try {
    const ok = await currentTrack.importFile(new File([example], 'rc11-synthetic.gpx', { type: 'application/gpx+xml' }))
    if (!ok) message.value = '示例未能载入，请检查 RC11 本机后端。'
  } finally { pending.value = false }
}
</script>

<template>
  <div
    v-if="!currentTrack.route.value && !currentTrack.loading.value && !currentTrack.sessionNotice.value"
    class="review-sample"
  >
    <button
      type="button"
      :disabled="pending || !!basemapKey"
      @click="openSample"
    >
      载入合成示例
    </button>
    <p role="status">
      {{ message || (basemapKey ? '请先切回本地底图，再载入离线示例。' : '武功山样区 · 两段模拟轨迹，仅供本机验收。') }}
    </p>
  </div>
</template>

<style scoped>
.review-sample { display: grid; justify-items: inherit; align-items: start; gap: 4px; margin: 8px 0; }
.review-sample button { justify-self: center; color: #22533f; background: #f7fbf7; border: 1px solid #97b4a4; padding: 7px 13px; border-radius: 7px; }
.review-sample p { margin: 0; font-size: 13px; color: #425b4f; }
</style>
