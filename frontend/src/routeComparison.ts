import { shallowReactive, shallowReadonly } from 'vue'
import { analyzeComparisonGpx, type LocalRoute, type RouteComparisonSummary } from './api'

export const comparisonSlots = ['A', 'B'] as const
type SlotId = (typeof comparisonSlots)[number]
type Slot = { status: 'empty' } |
  { status: 'loading'; fileName: string } |
  { status: 'ready'; fileName: string | null; summary: RouteComparisonSummary } |
  { status: 'error'; fileName: string; message: string }

export function createRouteComparison(analyze = analyzeComparisonGpx) {
  const slots = shallowReactive<Record<SlotId, Slot>>({ A: { status: 'empty' }, B: { status: 'empty' } })
  const pending: Partial<Record<SlotId, globalThis.AbortController>> = {}

  function clear(id: string) {
    if (id !== 'A' && id !== 'B') return
    pending[id]?.abort()
    delete pending[id]
    slots[id] = { status: 'empty' }
  }

  async function select(id: string, file: File) {
    if (id !== 'A' && id !== 'B') return
    clear(id)
    const fileName = file.name
    if (!/\.gpx(?:\+xml)?$/i.test(fileName) || file.size > 10 * 1024 * 1024) {
      slots[id] = { status: 'error', fileName, message: '请选择不超过 10 MB 的 .gpx 或 .gpx+xml 文件。' }
      return
    }

    const request = new globalThis.AbortController()
    pending[id] = request
    slots[id] = { status: 'loading', fileName }
    try {
      const summary = await analyze(file, request.signal)
      if (pending[id] === request) slots[id] = { status: 'ready', fileName, summary }
    } catch (error) {
      if (pending[id] === request) {
        const message = error instanceof Error ? error.message : '无法分析路线，请重新选择 GPX 文件。'
        slots[id] = { status: 'error', fileName, message }
      }
    } finally {
      if (pending[id] === request) delete pending[id]
    }
  }

  function useCurrentAsA(route: LocalRoute) {
    clear('A')
    const { distance_m, ascent_m, descent_m, min_elevation_m, max_elevation_m, elevation_coverage_pct,
      highest_point, lowest_point, parameters, warnings } = route.analysis
    slots.A = { status: 'ready', fileName: null, summary: {
      profile: route.analysis.profile, timing: route.analysis.timing, name: route.name, point_count: route.point_count, segment_count: route.segments.length,
      distance_m, ascent_m, descent_m, min_elevation_m, max_elevation_m, elevation_coverage_pct,
      highest_point, lowest_point, parameters, warnings,
    } }
  }

  function clearAll() { comparisonSlots.forEach(clear) }

  return { slots: shallowReadonly(slots), select, clear, clearAll, useCurrentAsA }
}

export function comparisonDifference(a: number | null, b: number | null) {
  if (a === null || b === null || !Number.isFinite(a) || !Number.isFinite(b)) return null
  const difference = b - a
  return Number.isFinite(difference) ? difference : null
}
