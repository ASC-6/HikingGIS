import { computed, ref } from 'vue'

/** Display state only: never fetch or modify analysis data. */
export function createChartLayers() {
  const elevation = ref(true)
  const slope = ref(true)
  const kind = computed(() => elevation.value ? slope.value ? 'combined' : 'elevation' : 'slope')
  function toggle(layer: 'elevation' | 'slope') {
    const current = layer === 'elevation' ? elevation : slope
    const other = layer === 'elevation' ? slope : elevation
    if (!current.value || other.value) current.value = !current.value
  }
  function reset() { elevation.value = true; slope.value = true }
  return { elevation, slope, kind, toggle, reset }
}
