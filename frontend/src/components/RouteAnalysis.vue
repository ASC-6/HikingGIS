<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, nextTick, ref, watch } from 'vue'
import AnalysisChart from './AnalysisChart.vue'
import RouteMetrics from './RouteMetrics.vue'
import { getRouteImagery, getViewpoints, type LocalRoute, type ProfilePoint, type RouteImagery, type ViewpointFeature } from '../api'
import { mapHeight, panView, zoomView, imageryContains, pickTrackSample, type MapView } from '../routeMap'

const props = defineProps<{ route: LocalRoute | null; loading: boolean; error: string }>()
const emit = defineEmits<{ import: []; immersive: [value: boolean] }>()
const page = ref<globalThis.HTMLElement | null>(null)
const dock = ref<globalThis.HTMLElement | null>(null)
const fullscreenButton = ref<globalThis.HTMLButtonElement | null>(null)
const immersive = ref(false)
const compact = ref(false)
const transitioning = ref(false)
const fullscreenMode = ref('')
let dockObserver: globalThis.ResizeObserver | undefined
let previousOverflow = ''
let transitionAnimation: globalThis.Animation | undefined
function updateDockSpace() { page.value?.style.setProperty('--dock-height', `${dock.value?.offsetHeight ?? 310}px`) }
async function setImmersive(value: boolean, before = dock.value?.getBoundingClientRect()) {
  immersive.value = value
  emit('immersive', value)
  if (value) { previousOverflow = document.body.style.overflow; document.body.style.overflow = 'hidden' }
  else document.body.style.overflow = previousOverflow
  await nextTick()
  updateDockSpace()
  await new Promise<void>(resolve => window.requestAnimationFrame(() => resolve()))
  const after = dock.value?.getBoundingClientRect()
  if (before && after && after.width && after.height && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    transitionAnimation?.cancel()
    transitionAnimation = dock.value?.animate([
      { transform: `translate(${before.left - after.left}px, ${before.top - after.top}px) scale(${before.width / after.width}, ${before.height / after.height})`, borderRadius: value ? '18px' : '26px' },
      { transform: 'translate(0, 0) scale(1, 1)', borderRadius: value ? '26px' : '18px' },
    ], { duration: 380, easing: 'cubic-bezier(.22,.7,.25,1)', composite: 'add' })
  }
  if (!value) fullscreenButton.value?.focus()
}
async function toggleFullscreen() {
  if (transitioning.value) return
  transitioning.value = true
  const before = dock.value?.getBoundingClientRect()
  try {
    if (immersive.value) {
      if (document.fullscreenElement) await document.exitFullscreen()
      if (immersive.value) await setImmersive(false, before)
      fullscreenMode.value = ''
    } else {
      try { if (!page.value?.requestFullscreen) throw new Error('unsupported'); await page.value.requestFullscreen(); fullscreenMode.value = '浏览器全屏' }
      catch { fullscreenMode.value = '浏览器未允许全屏，已使用页面沉浸模式；Esc 可退出。' }
      await setImmersive(true, before)
    }
  } finally { transitioning.value = false }
}
function onFullscreenChange() {
  if (!document.fullscreenElement && immersive.value) { void setImmersive(false); fullscreenMode.value = '' }
}
function onEscape(event: globalThis.KeyboardEvent) { if (event.key === 'Escape' && immersive.value && !document.fullscreenElement) void toggleFullscreen() }
watch(dock, (element) => { dockObserver?.disconnect(); if (element) { dockObserver = new globalThis.ResizeObserver(updateDockSpace); dockObserver.observe(element) } })
onMounted(() => { document.addEventListener('fullscreenchange', onFullscreenChange); window.addEventListener('keydown', onEscape) })
onBeforeUnmount(() => { dockObserver?.disconnect(); transitionAnimation?.cancel(); document.removeEventListener('fullscreenchange', onFullscreenChange); window.removeEventListener('keydown', onEscape); if (immersive.value) document.body.style.overflow = previousOverflow })
const imagery = ref<RouteImagery | null>(null)
const viewpoints = ref<ViewpointFeature[]>([])
const imageError = ref('')
const pointsError = ref('')
const tab = ref<'combined' | 'elevation' | 'slope'>('combined')
const showTrack = ref(true)
const selected = ref<ProfilePoint | null>(null)
const view = ref<MapView>({ x: 0, y: 0, w: 1000, h: 1000 })
let drag: { x: number; y: number; scale: number; startView: MapView; segment?: number } | null = null
const usableImage = computed(() => imagery.value && props.route && imageryContains(imagery.value.bounds, props.route.bounds) && !imageError.value ? imagery.value : null)
const imageStatus = computed(() => usableImage.value ? `${usableImage.value.source} / ${usableImage.value.acquired_on} / ${usableImage.value.resolution_m} m` : imageError.value || '当前路线不完全位于本地影像覆盖范围内，显示独立轨迹视图。')
const bounds = computed(() => usableImage.value?.bounds ?? (props.route ? {
  west: props.route.bounds.west - Math.max(.001, (props.route.bounds.east - props.route.bounds.west) * .12), east: props.route.bounds.east + Math.max(.001, (props.route.bounds.east - props.route.bounds.west) * .12),
  south: props.route.bounds.south - Math.max(.001, (props.route.bounds.north - props.route.bounds.south) * .12), north: props.route.bounds.north + Math.max(.001, (props.route.bounds.north - props.route.bounds.south) * .12),
} : { west: 0, east: 1, south: 0, north: 1 }))
const imageHeight = computed(() => mapHeight(bounds.value))
function x(lon: number) { return (lon - bounds.value.west) / (bounds.value.east - bounds.value.west) * 1000 }
function y(lat: number) { return (bounds.value.north - lat) / (bounds.value.north - bounds.value.south) * imageHeight.value }
const paths = computed(() => props.route?.segments.map(segment => ({ index: segment.segment_index, path: segment.coordinates.map(([lon, lat], index) => `${index ? 'L' : 'M'}${x(lon).toFixed(3)},${y(lat).toFixed(3)}`).join(' ') })) ?? [])
const ends = computed(() => { const segments = props.route?.segments.filter(s => s.coordinates.length) ?? []; return segments.length ? { start: segments[0].coordinates[0], end: segments.at(-1)!.coordinates.at(-1)! } : null })
const visiblePoints = computed(() => viewpoints.value.filter(p => { const [lon, lat] = p.geometry.coordinates; return lon >= bounds.value.west && lon <= bounds.value.east && lat >= bounds.value.south && lat <= bounds.value.north }))
const viewport = computed(() => `${view.value.x} ${view.value.y} ${view.value.w} ${view.value.h}`)
function resetView() { view.value = { x: 0, y: 0, w: 1000, h: imageHeight.value } }
watch(bounds, resetView, { immediate: true })
watch(() => props.route, () => { selected.value = null })
function zoom(factor: number, anchorX?: number, anchorY?: number) { view.value = zoomView(view.value, imageHeight.value, factor, anchorX, anchorY) }
function onWheel(event: globalThis.WheelEvent) {
  const svg = event.currentTarget as globalThis.SVGSVGElement
  const inverse = svg.getScreenCTM()?.inverse()
  const point = svg.createSVGPoint(); point.x = event.clientX; point.y = event.clientY
  const anchor = inverse ? point.matrixTransform(inverse) : null
  zoom(event.deltaY < 0 ? .8 : 1.25, anchor?.x, anchor?.y)
}
function startDrag(event: globalThis.PointerEvent) {
  const svg = event.currentTarget as globalThis.SVGSVGElement
  drag = { x: event.clientX, y: event.clientY, scale: svg.getScreenCTM()?.a || 1, startView: { ...view.value }, segment: (event.target as globalThis.SVGElement).dataset.segment !== undefined ? Number((event.target as globalThis.SVGElement).dataset.segment) : undefined }
  svg.setPointerCapture(event.pointerId)
}
function moveDrag(event: globalThis.PointerEvent) {
  if (drag) view.value = panView(drag.startView, imageHeight.value, (drag.x - event.clientX) / drag.scale, (drag.y - event.clientY) / drag.scale)
}
function endDrag(event: globalThis.PointerEvent) {
  if (!drag || !props.route) return
  const started = drag
  drag = null
  if (Math.hypot(event.clientX - started.x, event.clientY - started.y) > 5 || !showTrack.value) return
  const svg = event.currentTarget as globalThis.SVGSVGElement
  const matrix = svg.getScreenCTM()
  if (!matrix) return
  const project = (lon: number, lat: number): [number, number] => {
    const p = svg.createSVGPoint(); p.x = x(lon); p.y = y(lat)
    const screen = p.matrixTransform(matrix)
    return [screen.x, screen.y]
  }
  const point = pickTrackSample(props.route.segments, props.route.analysis.profile, project, [event.clientX, event.clientY], 14, started.segment)
  if (point) { selected.value = point; mapNotice.value = '' }
  else mapNotice.value = '请点击轨迹附近有有效高程的位置；缺高程段无法关联剖面。'
}
const mapNotice = ref('')
function mapKey(event: globalThis.KeyboardEvent) {
  const step = view.value.w * .12
  if (event.key === 'ArrowLeft') view.value = panView(view.value, imageHeight.value, -step, 0)
  else if (event.key === 'ArrowRight') view.value = panView(view.value, imageHeight.value, step, 0)
  else if (event.key === 'ArrowUp') view.value = panView(view.value, imageHeight.value, 0, -step)
  else if (event.key === 'ArrowDown') view.value = panView(view.value, imageHeight.value, 0, step)
  else if (event.key === '+' || event.key === '=') zoom(.8)
  else if (event.key === '-') zoom(1.25)
  else return
  event.preventDefault()
}
function focusPoint(point: ProfilePoint) { selected.value = point; view.value = panView(view.value, imageHeight.value, x(point.lon) - view.value.x - view.value.w / 2, y(point.lat) - view.value.y - view.value.h / 2) }
function metres(value: number | null) { return value === null ? '不可用' : `${Math.round(value).toLocaleString()} m` }
function percent(value: number | null) { return value === null ? '不可用' : `${value.toFixed(2)}%` }
function date(value: string | null) { return value ? new Date(value).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' }) : '未记录' }
onMounted(async () => {
  const [image, points] = await Promise.allSettled([getRouteImagery(), getViewpoints()])
  if (image.status === 'fulfilled') imagery.value = image.value
  else imageError.value = image.reason instanceof Error ? image.reason.message : '本地影像不可用'
  if (points.status === 'fulfilled') viewpoints.value = points.value.features
  else pointsError.value = '用户标注读取失败；GPX 轨迹和 Waypoint 仍可查看。'
})
</script>

<template>
  <main
    ref="page"
    class="route-analysis-page"
    :class="{ immersive, compact }"
  >
    <div
      v-if="loading"
      class="route-state"
      role="status"
    >
      正在读取当前 GPX 轨迹与分析结果…
    </div>
    <div
      v-else-if="error || !route"
      class="route-state"
    >
      <h2>{{ error ? '当前路线不可用' : '还没有路线' }}</h2><p role="alert">
        {{ error || '导入本地 GPX，即可查看轨迹、高程与坡度。' }}
      </p><button @click="emit('import')">
        导入 GPX
      </button>
    </div>
    <template v-else>
      <header class="route-heading">
        <div><h2>{{ route.name }}</h2><p>记录日期 {{ date(route.start_time) }}{{ route.end_time && date(route.end_time) !== date(route.start_time) ? ` — ${date(route.end_time)}` : '' }}（北京时间）<span>{{ route.segments.length }} 段 / {{ route.point_count.toLocaleString() }} 点</span></p></div><div class="route-source">
          <span :class="{ available: usableImage }">{{ usableImage ? '本地影像已匹配' : '独立轨迹视图' }}</span><p>{{ usableImage ? `Sentinel-2 L2A / ${usableImage.acquired_on} / ${usableImage.resolution_m} m` : 'WGS84 / GPS 高程' }}</p>
        </div>
      </header>
      <section
        class="route-map"
        aria-label="真实 GPX 路线地图"
      >
        <svg
          :viewBox="viewport"
          preserveAspectRatio="xMidYMid meet"
          role="img"
          aria-label="分段 GPX 地图，滚轮缩放，拖动平移"
          tabindex="0"
          @pointerdown="startDrag"
          @pointermove="moveDrag"
          @pointerup="endDrag"
          @pointercancel="drag = null"
          @wheel.prevent="onWheel"
          @keydown="mapKey"
        >
          <image
            v-if="usableImage"
            :href="usableImage.url"
            x="0"
            y="0"
            width="1000"
            :height="imageHeight"
            preserveAspectRatio="none"
            @error="imageError = '影像文件加载失败，已切换为独立轨迹视图。'"
          />
          <g
            v-if="showTrack"
            class="real-route-lines"
          ><path
            v-for="path in paths"
            :key="`outline-${path.index}`"
            class="route-outline"
            :d="path.path"
          /><path
            v-for="path in paths"
            :key="path.index"
            class="route-core"
            :data-segment="path.index"
            :d="path.path"
          /></g>
          <g
            v-if="ends && showTrack"
            class="real-markers"
          ><circle
            :cx="x(ends.start[0])"
            :cy="y(ends.start[1])"
            r="9"
            fill="#69C49A"
            stroke="#fff"
            stroke-width="3"
          /><rect
            :x="x(ends.end[0]) - 7"
            :y="y(ends.end[1]) - 7"
            width="14"
            height="14"
            fill="#E88949"
            stroke="#fff"
            stroke-width="3"
          /><text
            :x="x(ends.start[0]) - 22"
            :y="y(ends.start[1]) - 13"
          >起</text><text
            :x="x(ends.end[0]) + 13"
            :y="y(ends.end[1]) + 6"
          >终</text></g>
          <g
            v-for="(point, index) in route.waypoints"
            v-show="showTrack"
            :key="`w${index}`"
            class="real-waypoint"
          ><circle
            :cx="x(point.lon)"
            :cy="y(point.lat)"
            r="6"
          /><text
            :x="x(point.lon) + 10"
            :y="y(point.lat) - 7"
          >{{ point.name }}</text></g>
          <g
            v-for="point in visiblePoints"
            :key="point.id ?? point.properties.name"
            class="real-waypoint"
          ><circle
            :cx="x(point.geometry.coordinates[0])"
            :cy="y(point.geometry.coordinates[1])"
            r="6"
          /><text
            :x="x(point.geometry.coordinates[0]) + 10"
            :y="y(point.geometry.coordinates[1]) - 7"
          >{{ point.properties.name }}</text></g>
          <circle
            v-if="selected && showTrack"
            class="selected-marker"
            :cx="x(selected.lon)"
            :cy="y(selected.lat)"
            :r="7 * view.w / 1000"
            fill="white"
            stroke="#E88949"
            stroke-width="3"
            vector-effect="non-scaling-stroke"
          />
        </svg>
        <button
          ref="fullscreenButton"
          class="fullscreen-button"
          :disabled="transitioning"
          :aria-pressed="immersive"
          @click="toggleFullscreen"
        >
          {{ immersive ? '退出全屏' : '全屏展示' }} <span aria-hidden="true">⛶</span>
        </button>
        <span
          v-if="immersive"
          class="fullscreen-status"
          role="status"
        >{{ fullscreenMode }}</span>
        <div class="route-map-tools">
          <button
            aria-label="放大地图"
            @click="zoom(.8)"
          >
            ＋
          </button><button
            aria-label="缩小地图"
            @click="zoom(1.25)"
          >
            −
          </button><button
            aria-label="复位地图"
            @click="resetView"
          >
            ⌖
          </button>
        </div>
        <label class="route-track-toggle"><input
          v-model="showTrack"
          type="checkbox"
        > 显示轨迹</label>
        <div
          class="map-selection"
          aria-live="polite"
        >
          {{ selected ? `${(selected.distance_m / 1000).toFixed(3)} km / 第 ${selected.segment_index + 1} 段 / ${metres(selected.elevation_m)}` : '悬停剖面或点击轨迹，查看位置' }}
        </div>
        <div
          v-if="mapNotice"
          class="map-notice"
          role="status"
        >
          {{ mapNotice }}
        </div>
        <div class="route-map-credit">
          {{ imageStatus }}<br>二维等比例显示 / {{ (1000 / view.w).toFixed(1) }}×
        </div>
      </section>
      <section
        ref="dock"
        class="analysis-dock"
        aria-label="路线综合分析"
      >
        <div class="compact-metrics">
          <button
            v-if="immersive"
            class="dock-toggle"
            :aria-expanded="!compact"
            @click="compact = !compact"
          >
            {{ compact ? '展开分析' : '收起分析' }}
          </button>
          <strong>{{ (route.analysis.distance_m / 1000).toFixed(2) }} <small>km</small></strong><span>水平总里程</span><span>{{ route.segments.length }} 个轨迹段</span><span>GPS 高程</span><span
            v-if="route.analysis.warnings.some(w => w.includes('60%'))"
            class="quality-hint"
          >局部坡度含异常值，请查看数据质量</span>
        </div>
        <div
          v-show="!compact || !immersive"
          class="analysis-columns"
        >
          <section class="route-chart-panel">
            <div
              class="route-chart-tabs"
              aria-label="图表模式"
            >
              <h3>沿线起伏</h3><div>
                <button
                  :class="{ active: tab === 'combined' }"
                  :aria-pressed="tab === 'combined'"
                  @click="tab = 'combined'"
                >
                  叠加
                </button><button
                  :class="{ active: tab === 'elevation' }"
                  :aria-pressed="tab === 'elevation'"
                  @click="tab = 'elevation'"
                >
                  仅高程
                </button><button
                  :class="{ active: tab === 'slope' }"
                  :aria-pressed="tab === 'slope'"
                  @click="tab = 'slope'"
                >
                  仅坡度
                </button>
              </div>
            </div>
            <AnalysisChart
              :kind="tab"
              :profile="route.analysis.profile"
              :distance-km="route.analysis.distance_m / 1000"
              :selected="selected"
              :highest="route.analysis.highest_point"
              :lowest="route.analysis.lowest_point"
              @hover="selected = $event"
              @select="focusPoint"
            />
            <div class="chart-key">
              <span><i class="uphill" />上坡 ≥ +5%</span><span><i class="level" />平路 −5% 至 +5%（不含）</span><span><i class="downhill" />下坡 ≤ −5%</span>
            </div>
          </section>
          <RouteMetrics
            :analysis="route.analysis"
            @select="focusPoint"
          />
        </div>
        <details class="quality-details">
          <summary>详细指标与数据质量 <span>有效高程 {{ route.analysis.elevation_coverage_pct.toFixed(1) }}%</span></summary><div class="quality-content">
            <dl><div><dt>平均绝对坡度</dt><dd>{{ percent(route.analysis.slope_summary.mean_abs_slope_pct) }}</dd></div><div><dt>最大绝对坡度</dt><dd>{{ percent(route.analysis.slope_summary.max_abs_slope_pct) }}</dd></div><div><dt>海拔落差</dt><dd>{{ metres(route.analysis.elevation_range_m) }}</dd></div><div><dt>有效高程样点覆盖率</dt><dd>{{ route.analysis.elevation_coverage_pct.toFixed(2) }}%</dd></div></dl><div class="key-mileages">
              <template
                v-for="(point, key) in { '最大有效上坡': route.analysis.slope_summary.max_uphill_point, '最大有效下坡': route.analysis.slope_summary.max_downhill_point }"
                :key="key"
              >
                <button
                  v-if="point"
                  @click="focusPoint(point)"
                >
                  {{ key }} {{ point.slope_pct }}% / {{ (point.distance_m / 1000).toFixed(3) }} km / 第 {{ point.segment_index + 1 }} 段
                </button><p v-else>
                  {{ key }}不可用：没有对应有效区间。
                </p>
              </template>
            </div><p>距离为 WGS84 椭球水平测地线；每段独立 {{ route.analysis.parameters.spacing_m }} m 重采样和 5 点中值滤波。单次相邻高差 ≥ {{ route.analysis.parameters.climb_threshold_m }} m 才计入爬升/下降，不累计阈值以下的连续缓坡变化。极值来自处理后剖面。</p><p>平均坡度为有效区间绝对坡度按水平距离加权；最大坡度为有效区间绝对值最大值。圆环分母为有效坡度水平距离，高程覆盖率为有效样点数占比；不含高程区间不视为平路。垂直基准：{{ route.analysis.vertical_datum }}。</p><ul>
              <li
                v-for="warning in route.analysis.warnings"
                :key="warning"
              >
                {{ warning }}
              </li><li v-if="pointsError">
                {{ pointsError }}
              </li>
            </ul><p>{{ imageStatus }}。影像来源与许可详见本地 data/SOURCES.md。分析不提供实时导航或安全保障。</p>
          </div>
        </details>
      </section>
    </template>
  </main>
</template>
