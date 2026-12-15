<script setup lang="ts">
import { ref, useId } from 'vue'
import { surfaceModes, type SurfaceMode } from '../displayGrid'

export interface MapKey {
  title: string
  items: { label: string; color: string; code?: number }[]
  kind?: 'cover' | 'line' | 'area' | 'ramp' | 'aspect'
  note?: string
}
defineProps<{
  grid: boolean
  mode: SurfaceMode
  locked: boolean
  note: string
  groups: MapKey[]
  hasThemes: boolean
  hideThemes: boolean
  summary: string
}>()
defineEmits<{ theme: []; choose: [mode: SurfaceMode | 'fit']; reset: [] }>()
const expanded = ref(true)
const id = useId()
function ramp(group: MapKey) { return 'linear-gradient(90deg, ' + group.items.map(i => i.color).join(',') + ')' }
function aspectWheel(group: MapKey) {
  return 'conic-gradient(from -22.5deg,' +
    group.items.map((v, i) => v.color + ' ' + i * 45 + 'deg ' + (i + 1) * 45 + 'deg').join(',') + ')'
}
</script>

<template>
  <section
    v-if="grid || groups.length"
    class="map-legend"
    aria-label="地图内图例"
  >
    <div class="key-toolbar">
      <template v-if="grid">
        <div
          class="modes"
          role="group"
          aria-label="地表显示"
        >
          <button
            v-for="option in surfaceModes"
            :key="option.id"
            type="button"
            :aria-pressed="option.id === mode"
            :disabled="locked"
            @click="$emit('choose', option.id)"
          >
            {{ option.label }}
          </button>
        </div>
        <button
          v-if="hasThemes"
          type="button"
          class="theme-toggle"
          :aria-pressed="!hideThemes"
          @click="$emit('theme')"
        >
          {{ hideThemes ? '恢复专题' : '仅看底图' }}
        </button>
        <div class="fit-buttons">
          <button
            type="button"
            :disabled="locked"
            @click="$emit('reset')"
          >
            完整 DEM
          </button>
          <button
            type="button"
            :disabled="locked"
            title="仅改变视窗，保留三层自身的有效像元范围"
            @click="$emit('choose', 'fit')"
          >
            适配三层共同覆盖
          </button>
        </div>
      </template>
      <button
        type="button"
        class="key-toggle"
        :aria-expanded="expanded"
        :aria-controls="id"
        @click="expanded = !expanded"
      >
        {{ expanded ? '收起图例' : '展开图例' }}
      </button>
    </div>
    <p
      v-if="grid && (note || locked)"
      class="key-alert"
      role="status"
    >
      {{ note || '正在核验本地网格…' }}
    </p>
    <div
      v-show="expanded"
      :id="id"
      class="key-content"
      tabindex="0"
      aria-label="活动图层及图例"
    >
      <div
        v-for="group in groups"
        :key="group.title"
        class="key-group"
        :class="group.kind"
      >
        <strong>
          <i
            v-if="group.kind === 'aspect'"
            aria-hidden="true"
            class="compass"
            :style="{ background: aspectWheel(group) }"
          />
          {{ group.title }}
        </strong>
        <div class="key-labels">
          <div
            v-if="group.kind === 'ramp' && group.items.length > 1"
            aria-hidden="true"
            class="gradient"
            :style="{ background: ramp(group) }"
          />
          <ul :aria-label="group.title">
            <li
              v-for="item in group.items"
              :key="item.label"
              :title="item.code ? '类别码 ' + item.code : item.label"
            >
              <i
                aria-hidden="true"
                :style="{ background: item.color }"
              />
              <span>{{ item.label }}</span>
            </li>
          </ul>
          <span
            v-if="group.note"
            class="key-note"
          >{{ group.note }}</span>
        </div>
      </div>
      <p
        v-if="grid"
        class="key-foot"
      >
        <span>{{ summary || '边线标示 DEM 地表范围' }}</span>
        <span>{{ mode === 'rgb' || mode === 'compare' ? '源影像未覆盖处透明 · ' : '' }}{{ mode === 'cover' || mode === 'compare' ? '无分类处透明 · ' : '' }}DEM 无数据处无地表</span>
      </p>
    </div>
  </section>
</template>

<style scoped>
.map-legend {
  position: relative;
  container-type: inline-size;
  display: flex;
  flex: 0 1 auto;
  flex-direction: column;
  min-height: 0;
  max-height: 54%;
  border-top: 1px solid #b3c8bb;
  background: #f8faf7;
  color: #14372d;
  font-size: 13px;
  line-height: 1.4;
  font-variant-numeric: tabular-nums;
}
.key-toolbar, .modes, .fit-buttons { display: flex; align-items: center; gap: 3px; }
.key-toolbar { gap: 8px 14px; padding: 6px 12px; border-bottom: 1px solid #dbe4dc; flex-wrap: wrap; }
.map-legend .key-toolbar button { color: #245341; min-height: 32px; padding: 4px 10px; border: 1px solid transparent; background: transparent; border-radius: 5px; white-space: nowrap; }
.map-legend .modes { padding: 2px; border-radius: 6px; background: #e4ede6; }
.map-legend .modes button { min-height: 28px; min-width: 54px; }
.map-legend .key-toolbar button:hover { border-color: #91b5a1; }
.map-legend .modes button[aria-pressed=true] { background: #26614c; color: white; font-weight: 700; }
.map-legend .key-toolbar .theme-toggle { border-color: #c7d6ca; }
.map-legend .key-toolbar .key-toggle { margin-left: auto; border-color: #c7d6ca; background: white; }
.key-content { padding: 6px 14px 7px; overflow-y: auto; overscroll-behavior: contain; }
.key-group { display: grid; grid-template-columns: 7rem minmax(0,1fr); gap: 10px; align-items: center; }
.key-group + .key-group { padding-top: 5px; margin-top: 5px; border-top: 1px solid #dbe4dc; }
.key-group:only-of-type { min-height: 3.55em; }
.key-group strong { font-size: 13px; display: flex; align-items: center; gap: 6px; }
.key-group .compass { display: inline-block; flex: none; width: 2em; height: 2em; border-radius: 50%; }
.ramp .gradient { height: 10px; border: 1px solid #14372d30; border-radius: 3px; }
.ramp .gradient + ul { justify-content: space-between; font-variant-numeric: tabular-nums; }
.ramp .gradient + ul i { display: none; }
.key-labels ul { display: flex; gap: 4px 18px; flex-wrap: wrap; margin: 0; padding: 0; list-style: none; }
.key-group.cover ul { display: grid; grid-template-columns: repeat(6, minmax(0,1fr)); gap: 4px 6px; }
.key-labels li { display: flex; align-items: center; gap: 6px; min-height: 1.5em; }
.key-labels i { width: 1.05em; height: 1.05em; border-radius: 3px; border: 1px solid #183d3340; flex: none; }
.key-group.line i { width: 1.4em; height: 5px; }
.key-foot { font-size: 12px; display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 14px; margin: 4px 0 0; color: #425e50; }
.key-note { color: #425e50; font-size: 12px; }
.key-alert { position: absolute; left: 8px; bottom: calc(100% + 8px); max-width: calc(100% - 16px); z-index: 2; border-radius: 6px; font-size: 13px; color: #854119; margin: 0; padding: 4px 12px; background: #fff4e2; }
@container (width < 865px) {
  .key-group:only-of-type { min-height: 5.25em; }
  .key-group.cover ul { grid-template-columns: repeat(4, minmax(0,1fr)); }
  .key-group { grid-template-columns: 5.8rem minmax(0,1fr); gap: 5px; }
  .key-toolbar { padding: 5px 8px; gap: 4px; }
  .map-legend .key-toolbar button { padding-inline: 6px; }
  .map-legend .modes button { min-width: 44px; }
  .key-foot { gap: 0 6px; }
}
@container (width < 625px) {
  .key-group:only-of-type { min-height: 8.6em; }
  .key-group { display: block; }
  .key-group.cover ul { grid-template-columns: repeat(3, minmax(0,1fr)); }
  .key-content { padding-inline: 10px; }
  .fit-buttons { order: 3; }
  .key-labels ul { gap: 3px 12px; }
}
@container (width < 370px) {
  .key-group.cover ul { grid-template-columns: repeat(2, minmax(0,1fr)); }
}
@media (max-height: 640px) {
  .map-legend { max-height: 65%; }
  .key-toolbar { padding-block: 3px; }
  .key-content { padding-block: 3px; }
  .key-foot { margin-top: 2px; }
  @container (500px <= width < 625px) {
    .key-group:only-of-type { min-height: 0; }
    .key-group.cover ul { grid-template-columns: repeat(4, minmax(0,1fr)); gap: 1px 4px; }
    .key-labels li { min-height: 1.45em; gap: 4px; }
    .map-legend .key-toolbar button { padding-inline: 4px; }
    .map-legend .modes button { min-width: 40px; }
  }
}
</style>
