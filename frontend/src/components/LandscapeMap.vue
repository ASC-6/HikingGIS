<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import type { LandscapeCorridor, LocalRoute } from '../api'
import type { RasterLayer } from '../landscapeLayers'
import { radiusOutline } from '../landscapeLayers'
import { mapHeight, panView, zoomView, type MapBounds, type MapView } from '../routeMap'
import type { Overlay } from '../sentinel'

const props = defineProps<{
  route: LocalRoute | null
  demBounds: MapBounds | null
  raster: RasterLayer | null
  corridor?: LandscapeCorridor['corridor_geometry']
  observer: { lon: number; lat: number; radius: number } | null
  visible: boolean
  opacity: number
  layerName: string
  overlays?: Overlay[]
  mapLabel?: string
  emptyMessage?: string
}>()

type Position = [number, number]
const view = ref<MapView>({ x: 0, y: 0, w: 1000, h: 1000 })
const gridId = useId()
const unwrap = computed(() => !!props.overlays && !!props.route && props.route.bounds.east - props.route.bounds.west > 180)
function longitude(lon: number) { return unwrap.value && lon < 0 ? lon + 360 : lon }
let drag: { id: number; x: number; y: number; scale: number; view: MapView } | null = null
const observerRing = computed(() => props.observer ? radiusOutline(props.observer.lon, props.observer.lat, props.observer.radius) : [])
const corridorRings = computed(() => props.corridor?.type === 'Polygon' ? props.corridor.coordinates :
  props.corridor?.type === 'MultiPolygon' ? props.corridor.coordinates.flat() : [])
const overlays = computed(() => (props.overlays ?? []).map(layer => ({
  ...layer, rings: layer.geometry.type === 'Polygon' ? layer.geometry.coordinates :
    layer.geometry.type === 'MultiPolygon' ? layer.geometry.coordinates.flat() : [],
})))

function extent(positions: Iterable<Position>): MapBounds | null {
  const bounds = { west: Infinity, south: Infinity, east: -Infinity, north: -Infinity }
  for (const [lon, lat] of positions) {
    bounds.west = Math.min(bounds.west, longitude(lon)); bounds.east = Math.max(bounds.east, longitude(lon))
    bounds.south = Math.min(bounds.south, lat); bounds.north = Math.max(bounds.north, lat)
  }
  return Number.isFinite(bounds.west) ? bounds : null
}
const observerBounds = computed(() => extent(observerRing.value))
const corridorBounds = computed(() => extent(corridorRings.value.flat()))
const routeBounds = computed(() => unwrap.value
  ? extent(props.route?.segments.flatMap(segment => segment.coordinates) ?? [])
  : props.route?.bounds ?? null)
const aoiBounds = computed(() => extent(overlays.value.find(layer => layer.id === 'aoi')?.rings.flat() ?? []))
const layerBounds = computed(() => observerBounds.value ?? props.raster?.bounds ?? corridorBounds.value ?? aoiBounds.value)
const bounds = computed(() => {
  const positions: Position[] = overlays.value.flatMap(layer => layer.rings.flat())
  for (const item of [routeBounds.value, props.demBounds, props.raster?.bounds, corridorBounds.value, observerBounds.value]) {
    if (item) positions.push([item.west, item.south], [item.east, item.north])
  }
  const limits = extent(positions)
  if (!limits) return null
  const dx = Math.max(.0005, (limits.east - limits.west) * .1)
  const dy = Math.max(.0005, (limits.north - limits.south) * .1)
  return { west: limits.west - dx, south: limits.south - dy, east: limits.east + dx, north: limits.north + dy }
})
const height = computed(() => bounds.value ? mapHeight(bounds.value) : 1000)
function x(lon: number) { const b = bounds.value; return b ? (longitude(lon) - b.west) / (b.east - b.west) * 1000 : 0 }
function y(lat: number) { const b = bounds.value; return b ? (b.north - lat) / (b.north - b.south) * height.value : 0 }
function rectangle(b: MapBounds) { return { x: x(b.west), y: y(b.north), width: x(b.east) - x(b.west), height: y(b.south) - y(b.north) } }
function points(coordinates: Position[]) {
  return coordinates.map(([lon, lat]) => `${x(lon).toFixed(3)},${y(lat).toFixed(3)}`).join(' ')
}
const routePaths = computed(() => props.route?.segments.map(segment => ({
  index: segment.segment_index, points: points(segment.coordinates), single: segment.coordinates.length === 1 ? segment.coordinates[0] : null,
})) ?? [])
const corridorPath = computed(() => corridorRings.value.map(ring => `M ${points(ring)} Z`).join(' '))
function fit(target: MapBounds | null = null) {
  if (!target) { view.value = { x: 0, y: 0, w: 1000, h: height.value }; return }
  const r = rectangle(target)
  const fraction = Math.min(1, Math.max(.02, r.width / 1000 * 1.24, r.height / height.value * 1.24))
  const w = fraction * 1000, h = fraction * height.value
  view.value = panView({ x: 0, y: 0, w, h }, height.value, r.x + (r.width - w) / 2, r.y + (r.height - h) / 2)
}
watch([bounds, layerBounds], () => fit(layerBounds.value), { immediate: true })
function zoom(factor: number) { view.value = zoomView(view.value, height.value, factor, undefined, undefined, 20) }
function zoomOnWheel(event: globalThis.WheelEvent) {
  if (event.ctrlKey || event.metaKey || !event.deltaY || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return
  if (view.value.w >= 1000 && event.deltaY > 0) return
  event.preventDefault()
  zoom(event.deltaY < 0 ? .84 : 1 / .84)
}
function startPan(event: globalThis.PointerEvent) {
  if (event.button !== 0 || drag) return
  const svg = event.currentTarget as globalThis.SVGSVGElement
  const matrix = svg.getScreenCTM()
  if (!matrix || !matrix.a) return
  svg.setPointerCapture(event.pointerId)
  drag = { id: event.pointerId, x: event.clientX, y: event.clientY, scale: matrix.a, view: view.value }
}
function movePan(event: globalThis.PointerEvent) {
  if (drag?.id !== event.pointerId) return
  view.value = panView(drag.view, height.value, (drag.x - event.clientX) / drag.scale, (drag.y - event.clientY) / drag.scale)
}
function stopPan(event: globalThis.PointerEvent) { if (drag?.id === event.pointerId) drag = null }
function panBy(xFraction: number, yFraction: number) {
  view.value = panView(view.value, height.value, view.value.w * xFraction, view.value.h * yFraction)
}
</script>

<template>
  <div class="landscape-map">
    <div
      v-if="bounds"
      class="map-canvas"
    >
      <svg
        :viewBox="`${view.x} ${view.y} ${view.w} ${view.h}`"
        role="img"
        :aria-label="`${mapLabel || '景观空间地图'}，北向上。可拖动，或用方向键平移。`"
        tabindex="0"
        @pointerdown="startPan"
        @pointermove="movePan"
        @lostpointercapture="stopPan"
        @wheel="zoomOnWheel"
        @keydown.left.prevent="panBy(-.12, 0)"
        @keydown.right.prevent="panBy(.12, 0)"
        @keydown.up.prevent="panBy(0, -.12)"
        @keydown.down.prevent="panBy(0, .12)"
      >
        <defs>
          <pattern
            :id="gridId"
            width="50"
            height="50"
            patternUnits="userSpaceOnUse"
          >
            <path
              d="M 50 0 H 0 V 50"
              fill="none"
              stroke="#cfddd6"
              :stroke-width="view.w / 1000"
            />
          </pattern>
        </defs>
        <rect
          width="1000"
          :height="height"
          :fill="`url(#${gridId})`"
        />
        <image
          v-if="raster && visible"
          v-bind="rectangle(raster.bounds)"
          :href="raster.url"
          :opacity="opacity"
          :class="{ categorical: raster.categorical }"
          :data-layer="layerName"
          preserveAspectRatio="none"
        />
        <rect
          v-if="demBounds"
          v-bind="rectangle(demBounds)"
          class="dem-extent"
          fill="none"
          stroke="#317758"
          stroke-width="2"
          stroke-dasharray="5 4"
          vector-effect="non-scaling-stroke"
        />
        <path
          v-if="corridorPath && visible"
          :d="corridorPath"
          :opacity="opacity"
          fill="#91bde8"
          fill-opacity=".36"
          fill-rule="evenodd"
          stroke="#2d64a1"
          stroke-width="2"
          vector-effect="non-scaling-stroke"
        />
        <g
          v-for="layer in overlays"
          :key="layer.id"
        >
          <path
            :d="layer.rings.map(ring => `M ${points(ring)} Z`).join(' ')"
            :fill="layer.color"
            :stroke="layer.color"
            :fill-opacity="layer.highlighted ? .24 : .12"
            :stroke-width="layer.highlighted ? 3 : 1.5"
            fill-rule="evenodd"
            vector-effect="non-scaling-stroke"
          />
        </g>
        <g
          v-for="segment in routePaths"
          :key="segment.index"
        >
          <circle
            v-if="segment.single"
            :cx="x(segment.single[0])"
            :cy="y(segment.single[1])"
            :r="view.w / 250"
            fill="#733b4a"
          />
          <template v-else>
            <polyline
              :points="segment.points"
              class="route-halo"
            />
            <polyline
              :points="segment.points"
              class="route-line"
            />
          </template>
        </g>
        <g
          v-if="observer && visible"
          class="viewshed-observer"
        >
          <polygon
            :points="points(observerRing)"
            fill="none"
            stroke="#352649"
            stroke-dasharray="4 3"
            stroke-width="1.5"
            vector-effect="non-scaling-stroke"
          />
          <circle
            :cx="x(observer.lon)"
            :cy="y(observer.lat)"
            :r="view.w / 150"
            fill="#352649"
            stroke="white"
            stroke-width="1.5"
            vector-effect="non-scaling-stroke"
          />
        </g>
      </svg>
    </div>
    <p
      v-else
      class="map-empty"
    >
      {{ emptyMessage || '导入路线或选择 DEM 计算地形因子，即可定位空间图层。' }}
    </p>
    <footer
      v-if="bounds"
      class="map-footer"
    >
      <div
        class="map-controls"
      >
        <button
          type="button"
          aria-label="放大地图"
          @click="zoom(.75)"
        >
          ＋
        </button>
        <button
          type="button"
          aria-label="缩小地图"
          @click="zoom(1.33)"
        >
          −
        </button>
        <button
          type="button"
          @click="fit()"
        >
          复位范围
        </button>
        <button
          v-if="routeBounds"
          type="button"
          @click="fit(routeBounds)"
        >
          定位路线
        </button>
        <button
          v-if="layerBounds"
          type="button"
          @click="fit(layerBounds)"
        >
          {{ observer ? '定位观察点' : '定位图层' }}
        </button>
      </div>
      <p
        class="map-caption"
      >
        WGS84 经纬度（EPSG:4326）<span v-if="route"> · 紫红线：GPX 轨迹</span><span v-if="demBounds"> · 绿虚线：DEM 范围</span>
        <span v-if="overlays?.length"> · 绿：AOI · 金：足迹 · 蓝：联合覆盖</span>
      </p>
      <div class="map-corner">
        <slot name="legend" />
        <span
          class="map-north"
          aria-hidden="true"
        >↑ 北</span>
      </div>
    </footer>
  </div>
</template>

<style scoped>
.map-canvas,.map-empty{background:#edf4f0;border:1px solid #b7cbbf;border-radius:10px}
.map-canvas{position:relative;overflow:hidden}
.map-canvas svg{display:block;width:100%;height:clamp(310px,55vh,580px);touch-action:none;cursor:grab}
.map-canvas svg:active{cursor:grabbing}
.map-canvas svg:focus-visible{outline:3px solid #1e664f;outline-offset:-3px}
.map-north{white-space:nowrap;background:#fff;border:1px solid #b7cbbf;border-radius:6px;padding:4px 8px;pointer-events:none}
.categorical{image-rendering:pixelated}
.route-line,.route-halo{fill:none;stroke-linecap:round;stroke-linejoin:round;vector-effect:non-scaling-stroke}
.route-halo{stroke:#fff;stroke-width:4}.route-line{stroke:#733b4a;stroke-width:2}
.map-controls{display:flex;flex-wrap:wrap;gap:8px;margin-block:10px}
.map-controls button{min-height:44px;padding-inline:12px}
.map-empty{padding:30px 16px}.map-caption{margin-block:6px;font-size:13px}
@media(max-width:600px){.map-canvas svg{height:clamp(260px,44vh,400px)}}

.landscape-map {
  --edge: 12px;
  position: relative;
  height: 100%;
  display: grid;
  grid-template-rows: minmax(0, 1fr) auto;
  container-type: inline-size;
}
.map-canvas { border: 0; border-radius: 0; min-height: 0; }
.map-canvas svg { height: 100%; }
.map-empty { position: absolute; inset: 45% 12px auto; width: fit-content; margin: auto; padding: 12px; font-size: 14px; }
.map-footer {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 4px 12px;
  align-items: center;
  padding: 8px var(--edge);
  background: var(--gis-paper);
  border-top: 1px solid var(--gis-line);
}
.map-controls { margin: 0; }
.map-corner { grid-column: 2; grid-row: 1 / 3; display: flex; align-items: center; gap: 14px; pointer-events: none; }
.map-caption { grid-column: 1; margin: 0; color: var(--gis-muted); font-size: 12px; }
@container (max-width: 940px) {
  .map-footer:has(.worldcover) { grid-template-columns: minmax(0, 1fr); }
  .map-footer:has(.worldcover) .map-corner { grid-area: auto / 1; justify-content: flex-end; }
}
@container (max-width: 770px) {
  .map-footer { grid-template-columns: minmax(0, 1fr); }
  .map-corner { grid-area: auto / 1; justify-content: flex-end; }
  .map-controls { gap: 4px; }
  .map-controls button { padding-inline: 7px; }
}
</style>
