<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import {
  getCatalogDatasets, getLandscapeTerrain, getLandscapeLandcover, analyzeLandscapeViewshed,
  analyzeLandscapeCorridor, getLandscapeCoverPreview, saveLandscapeArtifact, type CatalogDataset, type LandscapeTerrain, type LandscapeViewshed,
  type LandscapeLandcover, type LandscapeCorridor, type LandscapeGrid,
} from '../api'
import { currentTrack } from '../currentTrack'
import { analysisRaster, geographicBounds, northUpGrid, viewshedObserver, type RasterField, type RasterLayer } from '../landscapeLayers'
import LandscapeMap from './LandscapeMap.vue'
import MapWorkbench from './MapWorkbench.vue'
import WorkbenchCard from './WorkbenchCard.vue'
import { sceneLandscapeSelection } from '../sceneLandscape'
import { parseQueryCoordinates } from '../terrainCoordinates'

const emit = defineEmits<{ scene: [] }>()

type Field = RasterField | 'worldcover' | 'corridor'
const names: Record<Field, string> = { slope_deg: '坡度', aspect_deg: '坡向', hillshade: '地形阴影', relief_m: '3×3 地形起伏度', viewshed: '视域', worldcover: 'WorldCover 土地覆盖', corridor: '路线走廊' }
const datasets = ref<CatalogDataset[]>([])
const datasetId = ref('')
const terrain = shallowRef<LandscapeTerrain | null>(null)
const viewshed = shallowRef<LandscapeViewshed | null>(null)
const corridor = ref<LandscapeCorridor | null>(null)
const cover = ref<LandscapeLandcover | null>(null)
const coverPreview = shallowRef<Awaited<ReturnType<typeof getLandscapeCoverPreview>> | null>(null)
const layerSettings = ref(Object.fromEntries(Object.keys(names).map(key => [key, { visible: true, opacity: .9 }])) as Record<Field, { visible: boolean; opacity: number }>)
const field = ref<Field>('slope_deg')
const settings = computed(() => layerSettings.value[field.value])
const raster = shallowRef<RasterLayer | null>(null)
const displayError = ref('')
const longitude = ref<string | number>('')
const latitude = ref<string | number>('')
const observerHeight = ref(1.7)
const targetHeight = ref(0)
const radius = ref(1000)
const buffer = ref(500)
const busy = ref(false)
const artifactParameters = ref<Partial<Record<'terrain' | 'viewshed' | 'corridor', Record<string, unknown>>>>({})
const pendingSave = ref<'terrain' | 'viewshed' | 'corridor' | null>(null)
const message = ref('请选择已登记 DEM，计算区域地形因子。')
const coverMessage = ref('正在检查土地覆盖数据…')
const currentRoute = computed(() => currentTrack.route.value)
const demBounds = computed(() => terrain.value?.bounds_wgs84 ?? viewshed.value?.bounds_wgs84 ?? null)
const observer = computed(() => field.value === 'viewshed' && viewshed.value ? viewshedObserver(viewshed.value) : null)
const corridorGeometry = computed(() => field.value === 'corridor' && corridor.value?.corridor_crs === 'EPSG:4326' ? corridor.value.corridor_geometry : undefined)
const activeGrid = computed(() => field.value === 'viewshed' ? viewshed.value : ['worldcover', 'corridor'].includes(field.value) ? null : terrain.value)
const available = computed(() => ({
  slope_deg: !!terrain.value, aspect_deg: !!terrain.value, hillshade: !!terrain.value,
  relief_m: !!terrain.value, viewshed: !!viewshed.value, worldcover: !!coverPreview.value, corridor: !!corridor.value,
}))
let disposed = false
let version = 0

function previewBounds(result: NonNullable<typeof coverPreview.value>) {
  const [west, south, east, north] = result.preview.bounds
  return geographicBounds(result.preview.horizontal_crs, { west, south, east, north })
}
function updateRaster() {
  const key = field.value
  try {
    let next: RasterLayer | null = null
    if (key === 'worldcover') {
      const result = coverPreview.value
      if (result) next = {
        url: `data:image/png;base64,${result.png_base64}`, bounds: previewBounds(result), categorical: true,
        legend: result.dataset.classes.map(item => ({ label: `${item.name}（${item.code}）`, color: item.color })),
        note: `${result.warning}。像元位置采用原始窗口范围；透明区域没有有效分类。`,
      }
    } else if (key === 'viewshed') {
      if (viewshed.value) next = analysisRaster(viewshed.value, viewshed.value.cells, key, '')
    } else if (key !== 'corridor' && terrain.value) {
      const units = { slope_deg: '°', aspect_deg: '°', hillshade: '', relief_m: 'm' }
      next = analysisRaster(terrain.value, terrain.value.fields[key], key, units[key])
    }
    raster.value = next
    displayError.value = ''
  } catch (cause) {
    raster.value = null
    displayError.value = cause instanceof Error ? cause.message : '地图图层无法显示。'
  }
}
watch([field, terrain, viewshed, coverPreview], updateRaster)
watch(datasetId, () => { version++; pendingSave.value = null; artifactParameters.value = {}; terrain.value = null; viewshed.value = null; corridor.value = null; field.value = 'slope_deg'; message.value = '数据集已更改，请重新执行分析。' }, { flush: 'sync' })
watch(currentTrack.currentTrackId, () => {
  version++; pendingSave.value = null; delete artifactParameters.value.corridor; corridor.value = null; coverPreview.value = null
  if (field.value === 'corridor' || field.value === 'worldcover') field.value = 'slope_deg'
  message.value = '路线已更改，可重新执行走廊分析。'
})

function sourceLabel(grid: LandscapeGrid) {
  return `${grid.source} · ${grid.license} · ${grid.horizontal_crs} · ${grid.vertical_datum} · ${grid.algorithm} · ${grid.width} × ${grid.height} 像元。`
}

async function saveResult(kind: 'terrain' | 'viewshed' | 'corridor') {
  const parameters = artifactParameters.value[kind]
  if (!parameters || busy.value || pendingSave.value !== kind) return
  pendingSave.value = null
  busy.value = true
  try {
    const result = await saveLandscapeArtifact({ ...parameters, kind })
    if (!disposed) message.value = `已保存至本机空间目录。成果编号 ${result.artifact_id}。`
  } catch (cause) {
    if (!disposed) message.value = cause instanceof Error ? cause.message : '成果保存失败。'
  } finally { if (!disposed) busy.value = false }
}

async function loadTerrain() {
  if (!datasetId.value || busy.value) return
  const run = ++version
  busy.value = true; message.value = '正在计算真实 DEM 地形因子…'
  try {
    const result = await getLandscapeTerrain(datasetId.value)
    if (disposed || run !== version) return
    northUpGrid(result, result.fields.slope_deg)
    terrain.value = result; field.value = 'slope_deg'
    artifactParameters.value.terrain = { dataset_id: result.dataset_id }
    message.value = '地形因子已计算；本次结果仅在内存中，尚未登记或保存。'
  } catch (cause) { if (!disposed && run === version) message.value = cause instanceof Error ? cause.message : '地形因子计算失败。' }
  finally { if (!disposed) busy.value = false }
}
async function calculateViewshed() {
  if (!datasetId.value || busy.value) return
  const position = parseQueryCoordinates(longitude.value, latitude.value)
  if (!position) {
    message.value = '请输入有效观察点经纬度。'; return
  }
  const [lon, lat] = position
  const run = ++version
  busy.value = true; message.value = '正在计算视域；较大半径可能较慢…'
  try {
    const parameters = { dataset_id: datasetId.value, longitude: lon, latitude: lat,
      observer_height_m: observerHeight.value, target_height_m: targetHeight.value, radius_m: radius.value }
    const result = await analyzeLandscapeViewshed(parameters)
    if (disposed || run !== version) return
    northUpGrid(result, result.cells)
    viewshed.value = result; field.value = 'viewshed'
    sceneLandscapeSelection.value = { kind: 'viewshed', result }
    artifactParameters.value.viewshed = parameters
    message.value = '视域已计算；本次结果仅在内存中，尚未登记或保存。'
  } catch (cause) { if (!disposed && run === version) message.value = cause instanceof Error ? cause.message : '视域计算失败。' }
  finally { if (!disposed) busy.value = false }
}
async function calculateCorridor() {
  const trackId = currentTrack.currentTrackId.value
  if (!datasetId.value || !trackId || busy.value) return
  const run = ++version
  busy.value = true; message.value = '正在计算路线走廊分类与坡度交叉统计…'
  try {
    const bufferM = buffer.value
    const result = await analyzeLandscapeCorridor(datasetId.value, trackId, bufferM)
    if (disposed || run !== version) return
    corridor.value = result; field.value = 'corridor'
    sceneLandscapeSelection.value = { kind: 'corridor', result }
    artifactParameters.value.corridor = { dataset_id: datasetId.value, track_id: trackId, buffer_m: bufferM }
    message.value = '走廊统计已计算；本次结果仅在内存中，尚未登记或保存。'
  } catch (cause) { if (!disposed && run === version) message.value = cause instanceof Error ? cause.message : '走廊分析失败。' }
  finally { if (!disposed) busy.value = false }
}
async function loadCoverPreview() {
  const trackId = currentTrack.currentTrackId.value
  if (!trackId || busy.value) return
  const run = ++version
  busy.value = true; message.value = '正在读取路线附近的土地覆盖预览…'
  try {
    const result = await getLandscapeCoverPreview(trackId)
    if (disposed || run !== version) return
    if (!/^[A-Za-z0-9+/=]+$/.test(result.png_base64)) throw new Error('土地覆盖预览格式无效。')
    previewBounds(result)
    coverPreview.value = result; field.value = 'worldcover'
    message.value = '已读取土地覆盖预览；透明区域没有有效分类。'
  } catch (cause) { if (!disposed && run === version) message.value = cause instanceof Error ? cause.message : '土地覆盖预览失败。' }
  finally { if (!disposed) busy.value = false }
}
function useHighest() {
  const point = currentRoute.value?.analysis.highest_point
  if (!point) { message.value = '当前路线没有可用的 GPS 高程最高点。'; return }
  longitude.value = String(point.lon); latitude.value = String(point.lat)
  message.value = '已填入 GPS 高程最高点位置；视域高度仍来自所选 DEM。'
}

function viewInScene(kind: 'viewshed' | 'corridor') {
  if (kind === 'viewshed' && viewshed.value) sceneLandscapeSelection.value = { kind, result: viewshed.value }
  else if (kind === 'corridor' && corridor.value) sceneLandscapeSelection.value = { kind, result: corridor.value }
  else return
  emit('scene')
}
onMounted(async () => {
  try {
    const result = await getCatalogDatasets()
    if (!disposed) {
      datasets.value = result.datasets
      if (datasets.value.length === 1) {
        datasetId.value = datasets.value[0].dataset_id
        await loadTerrain()
      }
    }
  }
  catch (cause) { if (!disposed) message.value = cause instanceof Error ? cause.message : '无法读取 DEM 目录。' }
  try { const result = await getLandscapeLandcover(); if (!disposed) { cover.value = result; coverMessage.value = '' } }
  catch (cause) { if (!disposed) coverMessage.value = cause instanceof Error ? cause.message : '土地覆盖数据不可用。' }
})
onBeforeUnmount(() => { disposed = true; version++ })
</script>

<template>
  <MapWorkbench
    class="card-workbench"
    title="景观分析"
    :context="(currentRoute?.name || '尚未导入 GPX') + ' · ' + names[field]"
    panel-title="图层与空间分析"
    help="地图北向上。拖动或用方向键平移，使用地图下方工具缩放或定位。结果适用于本地探索分析。"
  >
    <template #map>
      <LandscapeMap
        :route="currentRoute"
        :dem-bounds="demBounds"
        :raster="raster"
        :corridor="corridorGeometry"
        :observer="observer"
        :visible="settings.visible"
        :opacity="settings.opacity"
        :layer-name="field"
      />
    </template>
    <WorkbenchCard
      title="图层显示"
      open
    >
      <div class="layer-controls">
        <label class="layer-select">图层
          <select v-model="field">
            <option
              v-for="(name, key) in names"
              :key="key"
              :value="key"
              :disabled="!available[key] && key !== field"
            >{{ name }}{{ available[key] ? '' : '（待计算或读取）' }}</option>
          </select>
        </label>
        <label class="layer-toggle"><input
          v-model="settings.visible"
          type="checkbox"
          :disabled="!available[field]"
        >显示当前图层</label>
        <label>图层不透明度 {{ Math.round(settings.opacity * 100) }}%
          <input
            v-model.number="settings.opacity"
            type="range"
            min="0"
            max="1"
            step="0.05"
            :disabled="!available[field]"
          >
        </label>
      </div>
      <p
        aria-live="polite"
        class="workbench-status"
      >
        {{ message }}
      </p>
      <p
        v-if="displayError"
        role="alert"
        class="landscape-error"
      >
        {{ displayError }}
      </p>
    </WorkbenchCard>
    <WorkbenchCard
      title="图例与来源"
      open
    >
      <ul
        v-if="raster"
        class="cover-legend"
        :aria-label="`${names[field]}图例`"
      >
        <li
          v-for="item in raster.legend"
          :key="item.label"
        >
          <span
            class="swatch"
            :style="{ background: item.color }"
          />{{ item.label }}
        </li>
      </ul>
      <template v-if="raster">
        <p>
          {{ raster.note }} <template v-if="observer">
            请求半径 {{ observer.radius }} m，虚线为近似范围。
          </template>
        </p>
        <p v-if="activeGrid">
          {{ sourceLabel(activeGrid) }}
        </p>
        <p v-if="field === 'worldcover' && cover">
          {{ cover.source }} {{ cover.year }} · {{ cover.license }} · {{ cover.crs }} · {{ cover.nominal_resolution_m }} m。
        </p>
      </template>
      <p v-if="field === 'corridor' && corridor">
        {{ corridorGeometry ? `蓝色边界为参与统计的 ${corridor.landcover_statistics.buffer_m} m 缓冲走廊。交叉统计列于下方表格。` : '统计结果，尚无可渲染空间图层。' }}
      </p>
      <p v-else-if="!raster">
        当前图层暂无可显示的图例。
      </p>
    </WorkbenchCard>
    <WorkbenchCard
      title="地形数据"
      open
    >
      <label>地形数据 <select v-model="datasetId">
        <option value="">请选择本地 DEM</option>
        <option
          v-for="item in datasets"
          :key="item.dataset_id"
          :value="item.dataset_id"
        >{{ item.display_name || item.source_name }} · {{ item.resolution_m ?? '未知' }} m</option>
      </select></label>
      <p v-if="!datasets.length">
        当前本地目录没有可选 DEM，请先登记数据。
      </p>
      <button
        type="button"
        class="gis-primary"
        :disabled="!datasetId || busy"
        @click="loadTerrain"
      >
        计算地形因子
      </button>
      <p v-if="terrain">
        {{ terrain.source }} · {{ terrain.license }} · {{ terrain.horizontal_crs }} · {{ terrain.vertical_datum }}；{{ terrain.algorithm }}；{{ terrain.nodata_rule }}。起伏度使用 3×3 像元窗口。
      </p>
    </WorkbenchCard>
    <WorkbenchCard
      title="土地覆盖"
      open
    >
      <p v-if="cover">
        土地覆盖：{{ cover.source }}（{{ cover.year }}）· {{ cover.license }} · {{ cover.nominal_resolution_m }} m · {{ cover.crs }}。{{ cover.note }}
      </p>
      <p v-else>
        {{ coverMessage }}
      </p>
      <p v-if="cover">
        {{ cover.attribution }}
      </p>
      <button
        type="button"
        :disabled="!currentRoute || !cover || busy"
        @click="loadCoverPreview"
      >
        显示路线附近土地覆盖
      </button>
    </WorkbenchCard>
    <WorkbenchCard
      title="视域"
      open
    >
      <p>观察点按像元中心近似；可见性不包含树木、建筑、曲率和大气影响，不能用于安全判断。</p>
      <div class="controls">
        <label>经度（°）<input
          v-model="longitude"
          type="number"
          min="-180"
          max="180"
          step="any"
        ></label>
        <label>纬度（°）<input
          v-model="latitude"
          type="number"
          min="-90"
          max="90"
          step="any"
        ></label>
        <label>观察者高度（m）<input
          v-model.number="observerHeight"
          type="number"
          min="0"
          max="100"
          step="0.1"
        ></label>
        <label>目标高度（m）<input
          v-model.number="targetHeight"
          type="number"
          min="0"
          max="100"
          step="0.1"
        ></label>
        <label>半径（m，上限 5000）<input
          v-model.number="radius"
          type="number"
          min="1"
          max="5000"
          step="100"
        ></label>
      </div>
      <div class="workbench-actions">
        <button
          type="button"
          :disabled="!currentRoute || busy"
          @click="useHighest"
        >
          采用路线 GPS 最高点位置
        </button>
        <button
          type="button"
          class="gis-primary"
          :disabled="!datasetId || busy"
          @click="calculateViewshed"
        >
          计算视域
        </button>
      </div>
      <p v-if="viewshed">
        可视 {{ (viewshed.area_m2.visible_m2 / 1e6).toFixed(3) }} km² · 不可视 {{ (viewshed.area_m2.hidden_m2 / 1e6).toFixed(3) }} km² · 未知 {{ (viewshed.area_m2.unknown_m2 / 1e6).toFixed(3) }} km²。{{ viewshed.limitations }}
      </p>
      <button
        v-if="viewshed"
        type="button"
        @click="viewInScene('viewshed')"
      >
        在三维中查看视域
      </button>
    </WorkbenchCard>
    <WorkbenchCard
      title="路线走廊土地覆盖"
      open
    >
      <p>当前路线：{{ currentRoute?.name || '尚未导入 GPX' }}；仅使用当前本地数据，不上传路线。</p>
      <label>缓冲距离 <select v-model.number="buffer"><option :value="500">500 m</option><option :value="1000">1000 m</option></select></label>
      <button
        type="button"
        class="gis-primary"
        :disabled="!datasetId || !currentRoute || busy"
        @click="calculateCorridor"
      >
        计算走廊组成
      </button>
    </WorkbenchCard>
    <WorkbenchCard
      v-if="corridor"
      title="走廊统计"
      open
    >
      <p>{{ corridor.warning }}</p>
      <button
        type="button"
        @click="viewInScene('corridor')"
      >
        在三维中查看走廊
      </button>
      <template v-if="corridor.landcover_statistics.available">
        <p>有效覆盖约 {{ corridor.landcover_statistics.coverage_pct.toFixed(1) }}%；有效面积 {{ (corridor.landcover_statistics.valid_area_m2 / 1e6).toFixed(3) }} km²；NoData {{ (corridor.landcover_statistics.nodata_area_m2 / 1e6).toFixed(3) }} km²；范围外 {{ (corridor.landcover_statistics.outside_area_m2 / 1e6).toFixed(3) }} km²。</p>
        <table>
          <caption>土地覆盖面积估计</caption><thead><tr><th>类别</th><th>面积 km²</th><th>有效面积占比</th></tr></thead><tbody>
            <tr
              v-for="item in corridor.landcover_statistics.classes"
              :key="item.code"
            >
              <td>
                <span
                  class="swatch"
                  :style="{ background: item.color }"
                />{{ item.name }}
              </td><td>{{ (item.area_m2 / 1e6).toFixed(3) }}</td><td>{{ item.pct_of_valid.toFixed(1) }}%</td>
            </tr>
          </tbody>
        </table>
      </template>
      <p v-else>
        当前土地覆盖数据没有覆盖路线走廊。
      </p>
      <p>{{ corridor.slope_landcover.warning || (corridor.slope_landcover.available ? '' : '所选 DEM 未覆盖当前路线走廊。') }}</p>
      <table v-if="corridor.slope_landcover.available">
        <caption>DEM 范围内坡度 × 土地覆盖</caption><thead><tr><th>坡度</th><th>类别</th><th>面积 km²</th></tr></thead><tbody>
          <tr
            v-for="item in corridor.slope_landcover.classes"
            :key="`${item.slope_class}-${item.cover_code}`"
          >
            <td>{{ item.slope_class }}</td><td>{{ item.cover_name }}</td><td>{{ (item.area_m2 / 1e6).toFixed(3) }}</td>
          </tr>
        </tbody>
      </table>
    </WorkbenchCard>
    <WorkbenchCard
      title="成果保存"
      open
    >
      <p>分析结果先保留在当前页面。需要存档时可保存到本机。</p>
      <div
        v-show="artifactParameters.terrain || artifactParameters.viewshed || artifactParameters.corridor"
        class="workbench-actions"
      >
        <button
          v-for="kind in (['terrain', 'viewshed', 'corridor'] as const)"
          v-show="artifactParameters[kind]"
          :key="kind"
          type="button"
          :disabled="busy"
          @click="pendingSave = kind"
        >
          保存{{ { terrain: '地形因子', viewshed: '视域', corridor: '走廊统计' }[kind] }}到本机
        </button>
      </div>
      <div v-if="pendingSave">
        <p>保存会将分析结果和输入参数写入本机空间目录。</p>
        <div class="workbench-actions">
          <button
            type="button"
            class="gis-primary"
            :disabled="busy"
            @click="saveResult(pendingSave)"
          >
            确认保存成果
          </button>
          <button
            type="button"
            @click="pendingSave = null"
          >
            取消
          </button>
        </div>
      </div>
    </WorkbenchCard>
  </MapWorkbench>
</template>

<style scoped>
.controls, .layer-controls {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 10px;
}
.layer-select { grid-column: 1 / -1; }
label { display: grid; gap: 4px; margin-block: 6px; min-width: 0; }
.layer-toggle { display: flex; align-items: center; gap: 6px; }
select, input:not([type=checkbox],[type=range]) {
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--gis-line);
  border-radius: 7px;
  background: #fff;
  color: var(--gis-ink);
}
input[type=checkbox], input[type=range] { accent-color: var(--gis-green); }
input[type=range] { width: 100%; margin-inline: 0; }
.cover-legend { display: flex; flex-wrap: wrap; gap: 6px 14px; list-style: none; padding: 0; }
.cover-legend li { display: flex; align-items: center; }
.swatch { display: inline-block; flex: none; width: 11px; height: 11px; margin-right: 6px; border-radius: 2px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
caption { text-align: left; padding-block: 6px; font-weight: 650; }
th,td { text-align: left; border-bottom: 1px solid var(--line); padding: 5px 5px 5px 0; }
th:last-child,td:last-child { text-align: right; padding-right: 0; }
.landscape-error { color: #8f3127; }

</style>
