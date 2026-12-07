<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, onBeforeUnmount, ref } from 'vue'
import RouteAnalysis from './components/RouteAnalysis.vue'
import HomeOverview from './components/HomeOverview.vue'
import ProfessionalScene from './components/ProfessionalScene.vue'
import LandscapeAnalysis from './components/LandscapeAnalysis.vue'
import RemoteSensing from './components/RemoteSensing.vue'
import { publicAOIId, sceneSelections } from './sentinel'
import { currentTrack } from './currentTrack'
import { createRouteComparison } from './routeComparison'

const RouteComparison = defineAsyncComponent(() => import('./components/RouteComparison.vue'))
const comparisonTab = '双路线对比'
const tabs = ['首页概览', '路线分析', comparisonTab, '三维场景', '遥感数据', '景观分析']
function readTab() { return new globalThis.URLSearchParams(window.location.search).get('view') || '首页概览' }
const initialTab = readTab()
const active = ref(initialTab === 'route-analysis' ? '路线分析' : [...tabs, '成果导出'].includes(initialTab) ? initialTab : '首页概览')
const { route, loading, error, importError } = currentTrack
const comparison = createRouteComparison()
const comparisonOrigin = ref<string | null>(null)
const comparisonBack = computed(() => {
  const target = comparisonOrigin.value ?? '路线分析'
  return target === '路线分析' && !route.value ? '首页概览' : target
})
const picker = ref<HTMLInputElement | null>(null)
const fileError = ref('')
const importNotice = computed(() => {
  if (fileError.value || !importError.value) return fileError.value
  return route.value ? `新文件无法读取：${importError.value}。仍在使用「${route.value.name}」。` : importError.value
})
const immersive = ref(false)
const topbar = ref<globalThis.HTMLElement | null>(null)
const headerHeight = ref(76)
let headerObserver: globalThis.ResizeObserver | undefined
function choose(tab: string) {
  if (tab === comparisonTab && active.value !== comparisonTab) comparisonOrigin.value = active.value
  active.value = tab
  const url = new globalThis.URL(window.location.href)
  url.searchParams.set('view', tab === '路线分析' ? 'route-analysis' : tab)
  window.history.replaceState({}, '', url)
}
function openScene(productId: string) {
  const key = currentTrack.route.value ? currentTrack.currentTrackId.value ?? publicAOIId : publicAOIId
  sceneSelections.set(key, { id: productId, visible: true, opacity: .75 })
  choose('三维场景')
}
async function selectFile(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  input.value = ''
  fileError.value = ''
  if (!/\.gpx(?:\+xml)?$/i.test(file.name) || file.size > 10 * 1024 * 1024) {
    fileError.value = '请选择不超过 10 MB 的 .gpx 或 .gpx+xml 文件。'
    return
  }
  const origin = active.value
  if (await currentTrack.importFile(file) && active.value === origin) choose('路线分析')
}
function clearCurrentRoute() { fileError.value = ''; currentTrack.clear() }
function revalidate() { if (document.visibilityState === 'visible') void currentTrack.revalidate() }
onMounted(() => { void currentTrack.restore(); document.addEventListener('visibilitychange', revalidate); if (topbar.value) { headerObserver = new globalThis.ResizeObserver(entries => { headerHeight.value = entries[0].target.getBoundingClientRect().height }); headerObserver.observe(topbar.value) } })
onBeforeUnmount(() => { comparison.clearAll(); headerObserver?.disconnect(); document.removeEventListener('visibilitychange', revalidate) })
</script>

<template>
  <div
    class="app-shell v2-shell"
    :style="{ '--header-height': `${headerHeight}px` }"
  >
    <header
      ref="topbar"
      class="topbar"
      :inert="immersive"
    >
      <div class="brand">
        <img
          class="brand-logo"
          src="/brand/hikinggis-logo.png"
          alt="HikingGIS 山地徒步标志"
          width="48"
          height="48"
        ><div><h1>山地徒步路线景观分析</h1></div>
      </div>
      <nav
        class="top-nav"
        aria-label="主导航"
      >
        <button
          v-for="tab in tabs"
          :key="tab"
          :class="{ active: active === tab, 'comparison-tab': tab === comparisonTab }"
          :aria-current="active === tab ? 'page' : undefined"
          @click="choose(tab)"
        >
          {{ tab }}
        </button>
      </nav>
      <button
        class="import-action"
        :class="{ 'import-action-hidden': active === comparisonTab }"
        :disabled="loading"
        @click="picker?.click()"
      >
        {{ loading ? '正在读取…' : route ? '更换 GPX' : '导入 GPX' }}
      </button>
    </header>
    <input
      ref="picker"
      class="visually-hidden"
      type="file"
      accept=".gpx,.gpx+xml"
      aria-label="选择 GPX 文件"
      :disabled="loading"
      @change="selectFile"
    >
    <p
      v-if="importNotice && active !== comparisonTab"
      class="global-error"
      role="alert"
    >
      {{ importNotice }}
    </p>
    <p
      v-if="error && active !== '首页概览' && active !== '路线分析' && active !== comparisonTab"
      class="global-error"
      role="status"
    >
      {{ error }}
    </p>
    <RouteAnalysis
      v-show="active === '路线分析'"
      :route="route"
      :loading="loading"
      :error="error"
      @import="picker?.click()"
      @clear="clearCurrentRoute"
      @immersive="immersive = $event"
    />
    <HomeOverview
      v-show="active === '首页概览'"
      :route="route"
      :loading="loading"
      :error="error"
      @import="picker?.click()"
      @continue="choose('路线分析')"
      @navigate="choose($event)"
    />
    <RouteComparison
      v-if="active === comparisonTab"
      :comparison="comparison"
      :current-route="route"
      :back-label="comparisonBack === '首页概览' ? '返回首页' : `返回${comparisonBack}`"
      @back="choose(comparisonBack)"
    />
    <ProfessionalScene
      v-else-if="active === '三维场景'"
      @analysis="choose('路线分析')"
      @landscape="choose('景观分析')"
    />
    <LandscapeAnalysis
      v-else-if="active === '景观分析'"
      @scene="choose('三维场景')"
    />
    <RemoteSensing
      v-else-if="active === '遥感数据'"
      @import="picker?.click()"
      @scene="openScene"
    />
    <main
      v-else-if="active !== '路线分析' && active !== '首页概览'"
      class="module-empty"
    >
      <h2>{{ active }}</h2><p>统一成果导出尚未开放。</p><button @click="choose(route ? '路线分析' : '首页概览')">
        {{ route ? '返回路线分析' : '返回首页' }}
      </button>
    </main>
  </div>
</template>

<style scoped>
.import-action { flex: 0 0 8rem; padding-inline: 8px; }
.import-action-hidden { visibility: hidden; }
@media (min-width: 901px) { :global(html) { scrollbar-gutter: stable; } }
@media (max-width: 900px) { .comparison-tab:not(.active) { display: none; } }
</style>
