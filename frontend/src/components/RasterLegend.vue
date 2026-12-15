<script setup lang="ts">
import { computed } from 'vue'
import type { RasterLayer } from '../landscapeLayers'

const props = defineProps<{ layer: RasterLayer; title: string }>()
const ticks = computed(() => props.layer.legend.map(item => item.label.split(' ')[0]))
const unit = computed(() => props.layer.categorical ? '' : props.layer.legend[0]?.label.split(' ')[1])
const gradient = computed(() => {
  const colors = props.layer.legend.map(item => item.color)
  return colors.length === 1 ? colors[0] : 'linear-gradient(to right, ' + colors.join(', ') + ')'
})
</script>

<template>
  <aside
    class="landscape-map-legend"
    :class="{ worldcover: layer.legendLayout === 'worldcover' }"
    :aria-label="title + '图例'"
  >
    <header><strong>{{ title }}</strong><span>{{ unit }}</span></header>
    <ul
      v-if="layer.categorical"
      class="classes"
      :class="{ many: layer.legend.length > 4 }"
    >
      <li
        v-for="item in layer.legend"
        :key="item.label"
        :title="item.code == null ? undefined : item.label + '（' + item.code + '）'"
        :aria-label="item.code == null ? undefined : item.label + '，分类编码 ' + item.code"
      >
        <span :style="{ background: item.color }" />{{ item.label }}
      </li>
    </ul>
    <template v-else>
      <div
        class="scale"
        :style="{ background: gradient }"
      />
      <div class="ticks">
        <span
          v-for="(tick, index) in ticks"
          :key="index"
        >{{ tick }}</span>
      </div>
    </template>
  </aside>
</template>

<style scoped>
.landscape-map-legend { width: min(264px, 60cqw); font-size: 12px; color: var(--gis-ink); line-height: 1.4; }
header { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 5px; font-size: 13px; }
.scale { height: 10px; border-radius: 2px; box-shadow: inset 0 0 0 1px #18332a22; }
.ticks { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; text-align: center; font-variant-numeric: tabular-nums; margin-top: 3px; }
.ticks span:first-child:not(:only-child) { text-align: left; }
.ticks span:last-child:not(:only-child) { text-align: right; }
.classes { display: grid; grid-template-columns: repeat(3, 1fr); gap: 5px; list-style: none; padding: 0; margin: 0; }
.classes.many { grid-template-columns: repeat(4, 1fr); }
li { display: flex; align-items: center; gap: 5px; overflow-wrap: anywhere; }
li span { flex: none; width: 12px; height: 12px; border-radius: 2px; }
/* Separate track widths follow the longest name in each of the six columns. */
.worldcover { width: min(540px, calc(100cqw - 88px)); }
.worldcover .classes {
  grid-template-columns: repeat(6, max-content);
  justify-content: space-between;
  gap: 6px 12px;
  overflow-x: auto;
  pointer-events: auto;
}
.worldcover li { white-space: nowrap; }
.worldcover li span { box-shadow: inset 0 0 0 1px #18332a30; }
@container (max-width: 1040px) {
  .worldcover { width: min(506px, calc(100cqw - 88px)); }
}
</style>
