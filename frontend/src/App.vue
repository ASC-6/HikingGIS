<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref } from 'vue'
import RouteAnalysis from './components/RouteAnalysis.vue'
import HomeOverview from './components/HomeOverview.vue'
import ProfessionalScene from './components/ProfessionalScene.vue'
import { currentTrack } from './currentTrack'

const tabs = ['首页概览', '路线分析', '三维场景', '遥感数据', '景观评价', '成果导出']
function readTab() { return new globalThis.URLSearchParams(window.location.search).get('view') || '首页概览' }
const active = ref(readTab() === 'route-analysis' ? '路线分析' : tabs.includes(readTab()) ? readTab() : '首页概览')
const { route, currentTrackId, loading, error } = currentTrack
const picker = ref<HTMLInputElement | null>(null)
const fileError = ref('')
const immersive = ref(false)
const topbar = ref<globalThis.HTMLElement | null>(null)
const headerHeight = ref(76)
let headerObserver: globalThis.ResizeObserver | undefined
function choose(tab: string) {
  active.value = tab
  const url = new globalThis.URL(window.location.href)
  url.searchParams.set('view', tab === '路线分析' ? 'route-analysis' : tab)
  window.history.replaceState({}, '', url)
}
async function selectFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  fileError.value = ''
  if (!file.name.toLowerCase().endsWith('.gpx') || file.size > 10 * 1024 * 1024) {
    fileError.value = '请选择不超过 10 MB 的 .gpx 文件。'
    input.value = ''
    return
  }
  await currentTrack.importFile(file)
  if (route.value) choose('路线分析')
  input.value = ''
}
function revalidate() { if (document.visibilityState === 'visible' && currentTrackId.value && !loading.value) void currentTrack.load(currentTrackId.value) }
onMounted(() => { void currentTrack.restore(); document.addEventListener('visibilitychange', revalidate); if (topbar.value) { headerObserver = new globalThis.ResizeObserver(entries => { headerHeight.value = entries[0].target.getBoundingClientRect().height }); headerObserver.observe(topbar.value) } })
onBeforeUnmount(() => { headerObserver?.disconnect(); document.removeEventListener('visibilitychange', revalidate) })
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
          :class="{ active: active === tab }"
          :aria-current="active === tab ? 'page' : undefined"
          @click="choose(tab)"
        >
          {{ tab }}
        </button>
      </nav>
      <button
        class="import-action"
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
      accept=".gpx"
      aria-label="选择 GPX 文件"
      :disabled="loading"
      @change="selectFile"
    >
    <p
      v-if="fileError"
      class="global-error"
      role="alert"
    >
      {{ fileError }}
    </p>
    <RouteAnalysis
      v-show="active === '路线分析'"
      :route="route"
      :loading="loading"
      :error="error"
      @import="picker?.click()"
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
    <ProfessionalScene v-if="active === '三维场景'" />
    <main
      v-else-if="active !== '路线分析' && active !== '首页概览'"
      class="module-empty"
    >
      <h2>{{ active }}</h2><p>本模块尚未接入当前路线。当前路线状态已保留，可返回路线分析。</p><button @click="choose('路线分析')">
        返回路线分析
      </button><div
        v-if="active === '遥感数据'"
        class="empty-3d-scene"
        aria-label="遥感中央空白场景"
      />
    </main>
  </div>
</template>
