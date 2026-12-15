import { ref, watch } from 'vue'
import { getCatalogStatus } from './api'

export function useHomeDemStatus(isActive: () => boolean) {
  const demState = ref<'checking' | 'registered' | 'missing' | 'unknown'>('checking')
  watch(isActive, (active, _previous, onCleanup) => {
    if (!active) return
    const controller = new globalThis.AbortController()
    onCleanup(() => controller.abort())
    demState.value = 'checking'
    void getCatalogStatus(controller.signal).then(status => {
      if (controller.signal.aborted) return
      const count = status.dem_count
      if (status.available === false || count === 0) demState.value = 'missing'
      else demState.value = status.available && typeof count === 'number' && Number.isInteger(count) && count > 0
        ? 'registered' : 'unknown'
    }).catch(() => {
      if (!controller.signal.aborted) demState.value = 'unknown'
    })
  }, { immediate: true, flush: 'sync' })
  return demState
}
