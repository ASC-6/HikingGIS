<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { GridComponent, TooltipComponent, MarkPointComponent, MarkLineComponent } from 'echarts/components'
import { LineChart, CustomChart } from 'echarts/charts'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsOption, CustomSeriesRenderItem } from 'echarts'
import type { ProfilePoint } from '../api'
import ExtremaMarker from './ExtremaMarker.vue'
import ExtremaDetails from './ExtremaDetails.vue'
import { profileSegments, slopeColor, slopeChartModel, sameSample, describeSample, distanceAxisLabel, selectedDistanceGuide } from '../chartModel'
import { nearestProfilePoint } from '../profile'

echarts.use([GridComponent, TooltipComponent, MarkPointComponent, MarkLineComponent, LineChart, CustomChart, CanvasRenderer])
const props = defineProps<{ kind: 'elevation' | 'slope' | 'combined'; distanceKm: number; profile: ProfilePoint[]; selected?: ProfilePoint | null; highest?: ProfilePoint | null; lowest?: ProfilePoint | null; stretch?: {from:number; to:number; segment:number}; compact?: boolean }>()
const emit = defineEmits<{ hover: [point: ProfilePoint]; select: [point: ProfilePoint] }>()
const target = ref<HTMLDivElement | null>(null)
const compactGuide = ref<number | null>(null)
const selectedIndex = computed(() => {
  const point = props.selected
  return point ? Math.max(0, props.profile.findIndex(sample => sameSample(sample, point))) : 0
})
const compactValueText = computed(() => {
  const point = props.profile[selectedIndex.value]
  return point ? `${(point.distance_m / 1000).toFixed(3)} km，第 ${point.segment_index + 1} 段` : ''
})
const sharedDistances = computed(() => {
  const duplicates = new Map<number, ProfilePoint[]>()
  let previous: ProfilePoint | undefined
  for (const point of props.profile) {
    if (previous && point.distance_m === previous.distance_m) {
      const matches = duplicates.get(point.distance_m) ?? [previous]
      matches.push(point)
      duplicates.set(point.distance_m, matches)
    }
    previous = point
  }
  return duplicates
})
let chart: echarts.ECharts | undefined
let observer: globalThis.ResizeObserver | undefined
let seriesPoints: ProfilePoint[][] = []
const markers = ref<Array<{ label: string; point: ProfilePoint; x: number; y: number; color: string }>>([])
function positionMarkers() {
  markers.value = []
  if (!chart || props.compact || props.kind === 'slope') return
  for (const item of [{ label: '最高点', point: props.highest, color: '#B25C25' }, { label: '最低点', point: props.lowest, color: '#34799F' }]) {
    if (!item.point || item.point.elevation_m === null || !Number.isFinite(item.point.elevation_m)) continue
    const [x, y] = chart.convertToPixel({ xAxisIndex: 0, yAxisIndex: 0 }, [item.point.distance_m / 1000, item.point.elevation_m]) as number[]
    if (Number.isFinite(x) && Number.isFinite(y)) markers.value.push({ ...item, point: item.point, x, y })
  }
}
const describe = describeSample
function compactPoint(offsetX: number, offsetY: number) {
  if (!props.compact || !chart) return undefined
  const position = [offsetX, offsetY]
  const lowerGrid = props.kind === 'combined' && chart.containPixel({ gridIndex: 1 }, position)
  if (!lowerGrid && !chart.containPixel({ gridIndex: 0 }, position)) return undefined
  const [distanceKm, ordinate] = chart.convertFromPixel({ gridIndex: lowerGrid ? 1 : 0 }, position) as number[]
  const point = nearestProfilePoint(props.profile, distanceKm * 1000)
  const matches = point ? sharedDistances.value.get(point.distance_m) : undefined
  if (!matches) return point
  // Segment boundaries can share a cumulative distance. Use the clicked axis
  // value to distinguish their points when both are represented in the plot.
  const delta = (sample: ProfilePoint) => {
    const value = lowerGrid || props.kind === 'slope' ? sample.slope_pct : sample.elevation_m
    return value === null ? Infinity : Math.abs(value - ordinate)
  }
  const selected = props.selected
  const first = (selected && matches.find(match => sameSample(match, selected))) || matches[0]
  return matches.reduce((best, match) => delta(match) < delta(best) ? match : best, first)
}
function onCompactKey(event: globalThis.KeyboardEvent) {
  if (!props.compact || !props.profile.length) return
  let index = selectedIndex.value
  switch (event.key) {
    case 'Home': index = 0; break
    case 'End': index = props.profile.length - 1; break
    case 'ArrowLeft':
    case 'ArrowDown': index = Math.max(0, index - 1); break
    case 'ArrowRight':
    case 'ArrowUp': index = Math.min(props.profile.length - 1, index + 1); break
    case 'Enter':
      event.preventDefault()
      emit('select', props.profile[index])
      return
    default: return
  }
  event.preventDefault()
  emit('hover', props.profile[index])
}
function render() {
  if (!target.value || !target.value.clientWidth || !target.value.clientHeight) return
  if (!chart) {
    chart = echarts.init(target.value)
    chart.getZr().on('mousemove', event => {
      const point = compactPoint(event.offsetX, event.offsetY)
      if (point && (!props.selected || !sameSample(props.selected, point))) emit('hover', point)
    })
    chart.getZr().on('click', event => {
      const point = compactPoint(event.offsetX, event.offsetY)
      if (point) emit('select', point)
    })
  }
  const combined = props.kind === 'combined'
  const slopeOnly = props.kind === 'slope'
  const groups = profileSegments(props.profile)
  const slope = slopeChartModel(props.profile, props.distanceKm, combined ? 'combined' : 'slope')
  seriesPoints = []
  const series: NonNullable<EChartsOption['series']> = []
  if (!slopeOnly) {
    for (const group of groups) {
      seriesPoints.push(group)
      const marks = [{ point: props.highest, color: '#E88949', name: '最高点' }, { point: props.lowest, color: '#579FCB', name: '最低点' }].filter(m => m.point && m.point.segment_index === group[0].segment_index)
      series.push({
        name: `第 ${group[0].segment_index + 1} 段高程`, type: 'line', showSymbol: group.length === 1, symbolSize: 5,
        data: group.map(p => [p.distance_m / 1000, p.elevation_m]), connectNulls: false, smooth: false,
        lineStyle: { width: 2, color: '#427D69' }, itemStyle: { color: '#427D69' }, areaStyle: { color: '#427D69', opacity: .09 },
        markLine: props.stretch?.segment === group[0].segment_index ? {
          symbol: 'none', label: { show:false }, lineStyle: { color:'#bd471c', width:2 },
          data:[{ xAxis:props.stretch.from/1000 },{ xAxis:props.stretch.to/1000 }],
        } : undefined,
        markPoint: { symbol: 'circle', symbolSize: 9, label: { show: false }, data: marks.map(m => ({ name: m.name, coord: [m.point!.distance_m / 1000, m.point!.elevation_m!], itemStyle: { color: m.color } })) },
      })
    }
  }
  if (props.kind !== 'elevation') {
    const intervals = slope.intervals
    seriesPoints.push(intervals.map(s => s.point))
    const renderItem: CustomSeriesRenderItem = (_params, api) => {
      const start = api.coord([api.value(0), 0])
      const end = api.coord([api.value(1), api.value(2)])
      return { type: 'rect', shape: { x: start[0], y: Math.min(start[1], end[1]), width: Math.max(.5, end[0] - start[0]), height: Math.max(1, Math.abs(end[1] - start[1])) }, style: { fill: slopeColor(Number(api.value(2))) } }
    }
    series.push({ id: 'slope-intervals', name: '坡度区间', type: 'custom', xAxisIndex: slope.axisIndex, yAxisIndex: slope.axisIndex, renderItem, clip: true,
      data: slope.data, encode: { x: [0, 1], y: 2 },
      tooltip: { trigger: 'item', formatter: param => describe(intervals[(param as { dataIndex: number }).dataIndex].point) },
    })
  }
  const x = { type: 'value' as const, min: slope.xMin, max: slope.xMax, axisLabel: distanceAxisLabel, axisTick: { show: false }, axisLine: { onZero: false, lineStyle: { color: '#BDC9C3' } }, splitLine: { show: false }, name: 'km', nameGap: 10, nameTextStyle: { color: '#566862' } }
  const y = { type: 'value' as const, scale: !slopeOnly, splitNumber: props.compact ? 3 : 4, name: slopeOnly ? '坡度 / %' : 'GPS 高程 / m', nameGap: props.compact ? 5 : 15, nameTextStyle: { color: '#566862' }, axisLabel: { color: '#566862', hideOverlap: true }, splitLine: { lineStyle: { color: '#E0E7E2', type: 'dashed' as const } } }
  const slopeY = { ...y, name: combined ? '' : '坡度 / %', min: slope.yMin, max: slope.yMax, interval: slope.yMax,
    axisLabel: { color: '#566862', fontSize: props.compact ? 12 : 10, formatter: (value: number) => `${value}%` },
    splitLine: { lineStyle: { color: '#BDC9C3', width: 1 } } }
  const compactGrid = { left: 60, right: 32 }
  const grid = props.compact
    ? combined ? [{ ...compactGrid, top: 22, bottom: '54%' }, { ...compactGrid, top: '54%', bottom: 26 }] : { ...compactGrid, top: 21, bottom: 25 }
    : combined ? [{ top: 24, left: 57, right: 30, bottom: 100 }, { height: 48, left: 57, right: 30, bottom: 30 }] : { top: 28, left: 57, right: 30, bottom: 32 }
  chart.setOption({
    animation: !props.compact && !window.matchMedia('(prefers-reduced-motion: reduce)').matches, animationDuration: 180,
    grid,
    xAxis: combined ? [{ ...x, axisLabel: { show: false }, name: '' }, { ...x, gridIndex: 1 }] : x,
    yAxis: combined ? [y, { ...slopeY, gridIndex: 1 }] : slopeOnly ? slopeY : y,
    tooltip: { show: !props.compact, trigger: 'axis', confine: true, backgroundColor: '#FFFFFF', borderColor: '#D5DED8', textStyle: { color: '#243A31', fontSize: 12 },
      formatter: items => {
        const item = (Array.isArray(items) ? items : [items]).find(i => seriesPoints[i.seriesIndex ?? -1]?.[i.dataIndex] && (i.data as unknown[])[1] !== null)
        const point = item ? seriesPoints[item.seriesIndex!]?.[item.dataIndex] : null
        return point ? describe(point) : '该位置高程不可用'
      },
    }, series,
  } satisfies EChartsOption, true)
  chart.off('updateAxisPointer')
  chart.off('mouseover')
  chart.off('click')
  if (props.compact) {
    focus()
    return
  }
  chart.on('updateAxisPointer', event => {
    const info = (event as { axesInfo?: Array<{ seriesDataIndices?: Array<{ seriesIndex: number; dataIndex: number }> }> }).axesInfo
    const match = info?.flatMap(axis => axis.seriesDataIndices ?? []).map(i => seriesPoints[i.seriesIndex]?.[i.dataIndex]).find(p => p && p.elevation_m !== null)
    if (match) emit('hover', match)
  })
  chart.on('mouseover', e => { const p = e.componentType === 'markPoint' ? e.name === '最高点' ? props.highest : props.lowest : seriesPoints[e.seriesIndex!]?.[e.dataIndex!]; if (p) emit('hover', p) })
  chart.on('click', e => {
    if (e.componentType === 'markPoint') { const p = e.name === '最高点' ? props.highest : props.lowest; if (p) emit('select', p) }
    else { const p = seriesPoints[e.seriesIndex!]?.[e.dataIndex!]; if (p) emit('select', p) }
  })
  focus()
  positionMarkers()
}
function focus() {
  if (!chart) return
  if (props.compact) {
    const pixel = props.selected ? chart.convertToPixel({ xAxisIndex: 0 }, props.selected.distance_m / 1000) : null
    compactGuide.value = typeof pixel === 'number' && Number.isFinite(pixel) ? pixel : null
    return
  }
  if (props.kind !== 'elevation') {
    chart.setOption({ series: [{ id: 'slope-intervals', markLine: {
      silent: true, symbol: ['none', 'none'], animation: false,
      lineStyle: { color: '#765B3E', type: 'dashed', width: 1.5 },
      data: props.selected ? [selectedDistanceGuide(props.selected)] : [],
    } }] })
  }
  if (!props.selected) { chart.dispatchAction({ type: 'hideTip' }); return }
  const seriesIndex = seriesPoints.findIndex(points => points.some(p => sameSample(p, props.selected!)))
  if (seriesIndex < 0) { chart.dispatchAction({ type: 'hideTip' }); return }
  const dataIndex = seriesPoints[seriesIndex].findIndex(p => sameSample(p, props.selected!))
  chart.dispatchAction({ type: 'downplay' })
  chart.dispatchAction({ type: 'highlight', seriesIndex, dataIndex })
  // Silent showTip avoids triggering a second map selection through the axis pointer.
  chart.dispatchAction({ type: 'showTip', seriesIndex, dataIndex }, { silent: true })
}
onMounted(() => { render(); observer = new globalThis.ResizeObserver(() => { if (chart) { chart.resize(); positionMarkers(); if (props.compact) focus() } else render() }); if (target.value) observer.observe(target.value) })
watch(() => [props.kind, props.profile, props.highest, props.lowest, props.compact, props.stretch], () => { render(); chart?.resize(); positionMarkers(); if (props.compact) focus() }, { flush: 'post' })
watch(() => props.selected, focus)
onBeforeUnmount(() => { observer?.disconnect(); const previous = chart; chart = undefined; previous?.dispose() })
</script>

<template>
  <div
    class="chart-frame"
    :class="{ 'chart-frame-compact': compact }"
  >
    <div
      ref="target"
      class="analysis-chart"
      :class="{ 'combined-chart': kind === 'combined' }"
      :role="compact ? 'slider' : 'img'"
      :tabindex="compact ? 0 : undefined"
      :aria-label="kind === 'combined' ? 'GPS 高程与紧凑正负坡度柱状图，横轴累计距离 km' : kind === 'slope' ? '正负坡度分析，横轴累计距离 km' : 'GPS 高程剖面，横轴累计距离 km'"
      :aria-valuemin="compact ? 0 : undefined"
      :aria-valuemax="compact ? profile.length - 1 : undefined"
      :aria-valuenow="compact ? selectedIndex : undefined"
      :aria-valuetext="compact ? compactValueText : undefined"
      :aria-description="compact ? '方向键选择采样点，回车定位三维场景' : undefined"
      @keydown="onCompactKey"
    />
    <span
      v-if="compact && compactGuide !== null"
      class="compact-chart-guide"
      :style="{ left: `${compactGuide}px` }"
      aria-hidden="true"
    />
    <ExtremaMarker
      v-for="marker in markers"
      :key="`${marker.label}-${marker.point.segment_index}-${marker.point.distance_m}-${marker.point.elevation_m}`"
      v-bind="marker"
      @select="emit('select', $event)"
    />
    <p
      v-if="!compact && selected && kind === 'slope' && selected.slope_pct === null"
      class="chart-selection-note"
      role="status"
    >
      {{ (selected.distance_m / 1000).toFixed(3) }} km / 第 {{ selected.segment_index + 1 }} 段：坡度不可用（段首或缺少连续有效高程）；虚线仅标示位置。
    </p>
  </div>
  <ExtremaDetails
    v-if="!compact"
    :highest="highest"
    :lowest="lowest"
  />
</template>

<style scoped>
.chart-frame-compact,
.chart-frame-compact .analysis-chart {
  height: 100%;
  min-height: 0;
}
.chart-frame-compact .analysis-chart { cursor: crosshair; }
.chart-frame-compact .analysis-chart:focus-visible { outline: 2px solid #25664f; outline-offset: -2px; }
.compact-chart-guide {
  position: absolute;
  inset-block: 21px 25px;
  border-left: 2px dashed #765b3e;
  pointer-events: none;
}
</style>
