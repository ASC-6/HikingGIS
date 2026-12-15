<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, useId } from 'vue'
import MetricHelp from './MetricHelp.vue'

defineProps<{ title: string; context: string; panelTitle: string; help: string; singlePanelToggle?: boolean }>()
const root = ref<globalThis.HTMLElement | null>(null)
const toggleButton = ref<globalThis.HTMLButtonElement | null>(null)
const panelId = useId()
const panelOpen = ref(!window.matchMedia('(max-width: 760px)').matches)
const fullscreen = ref(false)
const fallback = ref(false)

function syncFullscreen() { fullscreen.value = document.fullscreenElement === root.value || fallback.value }
async function toggleFullscreen() {
  if (fullscreen.value) {
    fallback.value = false
    if (document.fullscreenElement === root.value) await document.exitFullscreen()
  } else {
    try { await root.value?.requestFullscreen() }
    catch { fallback.value = true }
  }
  syncFullscreen()
}
function closePanel() { panelOpen.value = false; toggleButton.value?.focus() }
function onKey(event: globalThis.KeyboardEvent) {
  if (event.key !== 'Escape') return
  if (fallback.value) { fallback.value = false; syncFullscreen() }
  else if (!fullscreen.value && panelOpen.value && window.matchMedia('(max-width: 760px)').matches) closePanel()
}
onMounted(() => {
  document.addEventListener('fullscreenchange', syncFullscreen)
  document.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => {
  document.removeEventListener('fullscreenchange', syncFullscreen)
  document.removeEventListener('keydown', onKey)
})
</script>

<template>
  <main
    ref="root"
    class="gis-workbench"
    :class="{ 'is-expanded': panelOpen, 'css-fullscreen': fallback }"
    :aria-label="title"
  >
    <section
      class="gis-map"
      :aria-label="`${title}地图`"
    >
      <div class="gis-map-content">
        <slot name="map" />
      </div>
      <header class="gis-map-header">
        <div class="gis-map-title">
          <h2>{{ title }}</h2><p>{{ context }}</p>
        </div>
        <div
          class="gis-tools"
          aria-label="地图工具"
        >
          <slot name="tools" />
          <button
            type="button"
            :aria-pressed="fullscreen"
            @click="toggleFullscreen"
          >
            {{ fullscreen ? '退出全屏' : '全屏' }}
          </button>
          <button
            ref="toggleButton"
            type="button"
            :aria-expanded="panelOpen"
            :aria-controls="panelId"
            @click="panelOpen = !panelOpen"
          >
            {{ panelOpen ? '收起面板' : '打开面板' }}
          </button>
          <MetricHelp
            v-if="singlePanelToggle"
            label="地图操作"
            :explanation="help"
          />
          <details
            v-else
            class="gis-help"
          >
            <summary
              aria-label="地图操作帮助"
              title="地图操作帮助"
            >
              ?
            </summary>
            <p>{{ help }}</p>
          </details>
        </div>
      </header>
    </section>
    <aside
      v-show="panelOpen"
      :id="panelId"
      class="gis-sidebar"
      :aria-label="panelTitle"
    >
      <header class="gis-sidebar-head">
        <h3>{{ panelTitle }}</h3>
        <button
          v-if="!singlePanelToggle"
          type="button"
          @click="closePanel"
        >
          收起
        </button>
        <slot name="sidebar-header" />
      </header>
      <slot />
    </aside>
  </main>
</template>

<style>
.gis-workbench {
  --gis-ink: #18332a;
  --gis-muted: #496357;
  --gis-paper: #f8faf6;
  --gis-line: #cad9ce;
  --gis-green: #245f49;
  --gis-map-paper: #e5eee8;
  height: max(400px, calc(100dvh - var(--header-height, 76px) - 18px));
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  position: relative;
  margin: 8px;
  border: 1px solid var(--gis-line);
  border-radius: 12px;
  overflow: hidden;
  background: var(--gis-paper);
  color: var(--gis-ink);
}
.gis-workbench.is-expanded { grid-template-columns: minmax(0, 1fr) clamp(310px, 26vw, 380px); }
.gis-workbench:fullscreen,.gis-workbench.css-fullscreen { height: 100dvh; width: 100vw; margin: 0; border-radius: 0; }
.gis-workbench.css-fullscreen { position: fixed; inset: 0; z-index: 1000; }
.gis-map,.gis-map-content { position: relative; min-width: 0; min-height: 0; height: 100%; }
.gis-map-content { background: var(--gis-map-paper); }
.gis-map-header { position: absolute; inset: 12px 12px auto; display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; pointer-events: none; z-index: 2; }
.gis-map-title,.gis-tools { pointer-events: auto; }
.gis-map-title { border: 1px solid var(--gis-line); background: var(--gis-paper); border-radius: 8px; padding: 8px 12px; min-width: 0; }
.gis-map-title { max-width: 60%; }
.gis-map-title h2 { margin: 0; font-size: 17px; line-height: 1.3; }
.gis-map-title p { margin: 4px 0 0; font-size: 13px; color: var(--gis-muted); overflow-wrap: anywhere; }
.gis-tools { display: flex; gap: 4px; flex-wrap: wrap; justify-content: flex-end; }
.gis-workbench button,.gis-tools summary { font: inherit; font-size: 13px; min-height: 44px; padding: 6px 10px; border: 1px solid #a6bdb0; border-radius: 7px; background: #fff; color: var(--gis-ink); cursor: pointer; }
.gis-workbench button.metric-help { width: 32px; height: 32px; min-height: 32px; padding: 0; border: 0; background: transparent; }
.gis-workbench button:disabled { cursor: not-allowed; opacity: .54; }
.gis-workbench :focus-visible { outline: 3px solid var(--gis-green); outline-offset: 2px; }
.gis-workbench button.gis-primary { color: white; background: var(--gis-green); border-color: var(--gis-green); }
.gis-help { position: relative; }
.gis-tools summary { list-style: none; min-width: 44px; display: grid; place-items: center; }
.gis-help p { position: absolute; right: 0; top: 42px; width: min(290px, 70vw); padding: 12px; background: var(--gis-paper); border: 1px solid var(--gis-line); border-radius: 8px; font-size: 13px; }
.gis-sidebar { min-width: 0; height: 100%; overflow-y: auto; overflow-x: hidden; overscroll-behavior: contain; scroll-padding-block: 66px 12px; border-left: 1px solid var(--gis-line); }
.gis-sidebar-head { padding: 7px 12px; display: flex; align-items: center; justify-content: space-between; background: var(--gis-paper); border-bottom: 1px solid var(--gis-line); position: sticky; top: 0; z-index: 1; }
.gis-sidebar-head h3 { margin: 0; font-size: 15px; }
.gis-group { padding: 0 12px 10px; border-bottom: 1px solid var(--gis-line); overflow-wrap: anywhere; }
.gis-group > summary { padding: 11px 0; font-weight: 650; cursor: pointer; }
.gis-group:not([open]) { padding-bottom: 0; }
.gis-group p { font-size: 13px; line-height: 1.55; margin: 8px 0; }
.gis-group label { font-size: 13px; }
.gis-sidebar input:not([type=checkbox]),.gis-sidebar select { font: inherit; min-width: 0; max-width: 100%; min-height: 38px; }
.gis-group .gis-error { color: #8f3127; }
@media (max-width: 760px) {
  .gis-workbench,.gis-workbench.is-expanded { grid-template-columns: minmax(0, 1fr); margin: 4px; }
  .gis-sidebar { position: absolute; inset: auto 0 0; height: min(58%, 490px); background: var(--gis-paper); border: 1px solid var(--gis-line); border-radius: 12px 12px 0 0; z-index: 3; }
  .gis-map-header { inset: 8px 8px auto; align-items: flex-start; flex-direction: column; }
  .gis-map-title { max-width: 100%; }
  .gis-tools { justify-content: flex-start; }
  .gis-help p { right: auto; left: -48px; }
}
</style>
