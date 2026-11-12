<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { GridComponent, TooltipComponent, MarkPointComponent, MarkLineComponent } from 'echarts/components'
import { LineChart, CustomChart } from 'echarts/charts'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsOption, CustomSeriesRenderItem } from 'echarts'
import type { ProfilePoint } from '../api'
import { profileSegments, slopeColor, slopeIntervals, sameSample } from '../chartModel'

echarts.use([GridComponent, TooltipComponent, MarkPointComponent, MarkLineComponent, LineChart, CustomChart, CanvasRenderer])
const props = defineProps<{ kind: 'elevation' | 'slope' | 'combined'; distanceKm: number; profile: ProfilePoint[]; selected?: ProfilePoint | null; highest?: ProfilePoint | null; lowest?: ProfilePoint | null }>()
const emit = defineEmits<{ hover: [point: ProfilePoint]; select: [point: ProfilePoint] }>()
const target = ref<HTMLDivElement | null>(null)
let chart: echarts.ECharts | undefined
let observer: globalThis.ResizeObserver | undefined
let seriesPoints: ProfilePoint[][] = []
const describe = (p: ProfilePoint) => `${(p.distance_m / 1000).toFixed(3)} km / 第 ${p.segment_index + 1} 段<br/>GPS 高程 ${p.elevation_m?.toFixed(1) ?? '不可用'} m<br/>坡度 ${p.slope_pct ?? '不可用'} %`
function render() {
  if (!target.value) return
  chart ??= echarts.init(target.value)
  const combined = props.kind === 'combined'
  const slopeOnly = props.kind === 'slope'
  const groups = profileSegments(props.profile)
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
        markPoint: { symbol: 'circle', symbolSize: 9, label: { show: false }, data: marks.map(m => ({ name: m.name, coord: [m.point!.distance_m / 1000, m.point!.elevation_m!], itemStyle: { color: m.color } })) },
      })
    }
  }
  if (props.kind !== 'elevation') {
    const intervals = slopeIntervals(props.profile)
    seriesPoints.push(intervals.map(s => s.point))
    const renderItem: CustomSeriesRenderItem = (_params, api) => {
      const start = api.coord([api.value(0), combined ? .15 : 0])
      const end = api.coord([api.value(1), combined ? .85 : api.value(2)])
      return { type: 'rect', shape: { x: start[0], y: Math.min(start[1], end[1]), width: Math.max(.5, end[0] - start[0]), height: Math.max(1, Math.abs(end[1] - start[1])) }, style: { fill: slopeColor(Number(api.value(2))) } }
    }
    series.push({ name: '坡度区间', type: 'custom', xAxisIndex: combined ? 1 : 0, yAxisIndex: combined ? 1 : 0, renderItem, clip: true,
      data: intervals.map(s => [s.from, s.to, s.point.slope_pct!]), encode: { x: [0, 1], y: combined ? [] : 2 },
      tooltip: { trigger: 'item', formatter: param => describe(intervals[(param as { dataIndex: number }).dataIndex].point) },
    })
  }
  const x = { type: 'value' as const, min: 0, max: props.distanceKm || 1, axisLabel: { color: '#566862', formatter: (value: number) => `${Number(value.toFixed(2))}` }, axisTick: { show: false }, axisLine: { lineStyle: { color: '#BDC9C3' } }, splitLine: { show: false }, name: 'km', nameGap: 10, nameTextStyle: { color: '#566862' } }
  const y = { type: 'value' as const, scale: !slopeOnly, name: slopeOnly ? '坡度 / %' : 'GPS 高程 / m', nameTextStyle: { color: '#566862' }, axisLabel: { color: '#566862' }, splitLine: { lineStyle: { color: '#E0E7E2', type: 'dashed' as const } } }
  chart.setOption({
    animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches, animationDuration: 180,
    grid: combined ? [{ top: 28, left: 57, right: 30, bottom: 57 }, { height: 16, left: 57, right: 30, bottom: 32 }] : { top: 28, left: 57, right: 30, bottom: 32 },
    xAxis: combined ? [{ ...x, axisLabel: { show: false }, name: '' }, { ...x, gridIndex: 1 }] : x,
    yAxis: combined ? [y, { type: 'value', gridIndex: 1, min: 0, max: 1, show: false }] : y,
    tooltip: { trigger: 'axis', confine: true, backgroundColor: '#FFFFFF', borderColor: '#D5DED8', textStyle: { color: '#243A31', fontSize: 12 },
      formatter: items => {
        const item = (Array.isArray(items) ? items : [items]).find(i => seriesPoints[i.seriesIndex ?? -1]?.[i.dataIndex] && (i.data as unknown[])[1] !== null)
        const point = item ? seriesPoints[item.seriesIndex!]?.[item.dataIndex] : null
        return point ? describe(point) : '该位置高程不可用'
      },
    }, series,
  } satisfies EChartsOption, true)
  chart.off('updateAxisPointer')
  chart.on('updateAxisPointer', event => {
    const info = (event as { axesInfo?: Array<{ seriesDataIndices?: Array<{ seriesIndex: number; dataIndex: number }> }> }).axesInfo?.[0]
    const match = info?.seriesDataIndices?.map(i => seriesPoints[i.seriesIndex]?.[i.dataIndex]).find(p => p && p.elevation_m !== null)
    if (match) emit('hover', match)
  })
  chart.off('mouseover')
  chart.on('mouseover', e => { const p = e.componentType === 'markPoint' ? e.name === '最高点' ? props.highest : props.lowest : seriesPoints[e.seriesIndex!]?.[e.dataIndex!]; if (p) emit('hover', p) })
  chart.off('click')
  chart.on('click', e => {
    if (e.componentType === 'markPoint') { const p = e.name === '最高点' ? props.highest : props.lowest; if (p) emit('select', p) }
    else { const p = seriesPoints[e.seriesIndex!]?.[e.dataIndex!]; if (p) emit('select', p) }
  })
  focus()
}
function focus() {
  if (!chart || !props.selected) return
  const seriesIndex = seriesPoints.findIndex(points => points.some(p => sameSample(p, props.selected!)))
  if (seriesIndex < 0) return
  const dataIndex = seriesPoints[seriesIndex].findIndex(p => sameSample(p, props.selected!))
  chart.dispatchAction({ type: 'downplay' })
  chart.dispatchAction({ type: 'highlight', seriesIndex, dataIndex })
  // Silent showTip avoids triggering a second map selection through the axis pointer.
  chart.dispatchAction({ type: 'showTip', seriesIndex, dataIndex }, { silent: true })
}
onMounted(() => { render(); observer = new globalThis.ResizeObserver(() => chart?.resize()); if (target.value) observer.observe(target.value) })
watch(() => [props.kind, props.profile], render)
watch(() => props.selected, focus)
onBeforeUnmount(() => { observer?.disconnect(); chart?.dispose() })
</script>

<template>
  <div
    ref="target"
    class="analysis-chart"
    role="img"
    :aria-label="kind === 'combined' ? 'GPS 高程与坡度色带，横轴累计距离 km' : kind === 'slope' ? '正负坡度分析，横轴累计距离 km' : 'GPS 高程剖面，横轴累计距离 km'"
  />
</template>
