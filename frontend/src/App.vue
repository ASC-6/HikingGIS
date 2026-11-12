<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref } from 'vue'
import RouteAnalysis from './components/RouteAnalysis.vue'
import { currentTrack } from './currentTrack'

const tabs = ['首页概览', '路线分析', '三维场景', '遥感数据', '景观评价', '成果导出']
function readTab() { return new globalThis.URLSearchParams(window.location.search).get('view') || '首页概览' }
const active = ref(readTab() === 'route-analysis' ? '路线分析' : tabs.includes(readTab()) ? readTab() : '首页概览')
const { route, currentTrackId, loading, error } = currentTrack
const picker = ref<HTMLInputElement | null>(null)
const fileError = ref('')
const immersive = ref(false)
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
onMounted(() => { void currentTrack.restore(); document.addEventListener('visibilitychange', revalidate) })
onBeforeUnmount(() => document.removeEventListener('visibilitychange', revalidate))
</script>

<template>
  <div class="app-shell v2-shell">
    <header
      class="topbar"
      :inert="immersive"
    >
      <div class="brand">
        <div
          class="brand-mark"
          aria-hidden="true"
        >
          ⌁
        </div><div><h1>山地徒步路线景观分析</h1><p>HikingGIS / 路线工作台</p></div>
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
    <main
      v-if="active === '首页概览'"
      class="welcome-workspace"
    >
      <section class="welcome-hero panel">
        <h2>{{ route ? route.name : '从你的徒步记录开始' }}</h2>
        <p>{{ route ? '当前路线已就绪。地图、剖面和指标来自同一份 GPX，切换模块后可继续分析。' : '导入 GPX，沿着真实轨迹查看高程起伏与坡度变化。匹配覆盖范围时，叠加本地秋季遥感影像。' }}</p>
        <div class="welcome-actions">
          <button
            class="primary-action"
            :disabled="loading"
            @click="picker?.click()"
          >
            {{ loading ? '正在读取…' : route ? '更换 GPX 路线' : '导入 GPX 路线' }}
          </button><button
            v-if="route"
            class="secondary-action"
            @click="choose('路线分析')"
          >
            继续路线分析
          </button>
        </div>
        <p class="welcome-hint">
          支持 .gpx，最大 10 MB。文件仅发送到本机服务，原始记录保持不变。
        </p>
        <p
          v-if="error"
          role="alert"
          class="import-error"
        >
          {{ error }}
        </p>
      </section>
      <section class="workflow panel">
        <h3>{{ route ? '当前记录' : '分析流程' }}</h3><template v-if="route">
          <p>{{ route.point_count.toLocaleString() }} 个轨迹点 / {{ route.segments.length }} 个分段</p><p>水平测地线距离 {{ (route.analysis.distance_m / 1000).toFixed(2) }} km</p><p>高程来源：GPX GPS</p>
        </template><ol v-else>
          <li>选择本地 GPX 文件</li><li>查看真实轨迹与高程剖面</li><li>联动探索并切换全屏展示</li>
        </ol><p class="welcome-hint">
          刷新会验证并恢复当前路线；后端重启后需重新导入。
        </p>
      </section>
    </main>
    <main
      v-else-if="active === '三维场景'"
      class="empty-3d-scene"
      aria-label="三维场景空白背景"
    />
    <main
      v-else-if="active !== '路线分析'"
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
