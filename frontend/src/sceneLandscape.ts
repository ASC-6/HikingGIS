import { frequencyRaster } from './viewGroup'
import { shallowRef } from 'vue'
import type { SceneLandscapeResult } from './api'
import { geographicBounds, sceneViewshedRaster } from './landscapeLayers'
import type { MapBounds } from './routeMap'

export const sceneLandscapeSelection = shallowRef<SceneLandscapeResult | null>(null)

export function landscapeOverlayIssue(
  selection: SceneLandscapeResult, dataset: string, hash: string, trackId: string | null, chunked: boolean,
) {
  const { result } = selection
  if (result.dataset_id !== dataset || result.source_sha256 !== hash) return '该成果基于另一份 DEM，无法叠加到当前地表。'
  if (selection.kind === 'corridor' && selection.result.track_id !== trackId) return '该成果属于另一条路线，无法叠加到当前路线。'
  if (chunked) return selection.kind === 'viewshed' ? '当前分块 DEM 暂不支持视域纹理叠加。' : '当前分块 DEM 暂不支持路线周边统计轮廓贴图。'
  return null
}

export function boundsOverlap(a: MapBounds, b: MapBounds) {
  return a.west < b.east && b.west < a.east && a.south < b.north && b.south < a.north
}

export function corridorRings(geometry: Extract<SceneLandscapeResult, { kind: 'corridor' }>['result']['corridor_geometry']) {
  const groups = geometry?.type === 'Polygon' ? [geometry.coordinates] : geometry?.type === 'MultiPolygon' ? geometry.coordinates : []
  const rings = groups.flat()
  if (!rings.length || rings.some(ring => ring.length < 4 || ring.some(([lon, lat]) => !Number.isFinite(lon) ||
      !Number.isFinite(lat) || Math.abs(lon) > 180 || Math.abs(lat) > 90))) {
    throw new Error('该路线周边统计成果缺少有效的边界。')
  }
  return rings
}

export function sceneLandscapeTexture(selection: SceneLandscapeResult, surfaceBounds: MapBounds) {
  if (selection.kind === 'viewshed') {
    if (selection.result.observers) {
      const raster = frequencyRaster(selection.result, selection.result.observers.length)
      if (!boundsOverlap(raster.bounds, surfaceBounds)) throw new Error('对比格网与地表不重叠。')
      return raster
    }
    const raster = sceneViewshedRaster(selection.result)
    if (!boundsOverlap(raster.bounds, surfaceBounds)) throw new Error('视域成果与当前地表没有重叠。')
    return { ...raster, legend: [...raster.legend, { label: '范围外透明', color: 'transparent' }], note: selection.result.limitations }
  }
  const { result } = selection
  const bounds = geographicBounds(result.corridor_crs ?? '', surfaceBounds)
  const rings = result.segment_boundaries?.length
    ? result.segment_boundaries.flatMap(part => corridorRings(part.geometry))
    : corridorRings(result.corridor_geometry)
  const extent = { west: Infinity, east: -Infinity, south: Infinity, north: -Infinity }
  for (const ring of rings) for (const [lon, lat] of ring) {
    extent.west = Math.min(extent.west, lon); extent.east = Math.max(extent.east, lon)
    extent.south = Math.min(extent.south, lat); extent.north = Math.max(extent.north, lat)
  }
  if (!boundsOverlap(bounds, extent)) throw new Error('路线周边统计成果与当前地表没有重叠。')
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 1024
  const context = canvas.getContext('2d')
  if (!context) throw new Error('浏览器无法显示路线周边统计轮廓。')
  const color = '#7f48bc'
  context.strokeStyle = color
  context.lineWidth = 5
  for (const ring of rings) {
    context.beginPath()
    ring.forEach(([lon, lat], index) => {
      const x = (lon - bounds.west) / (bounds.east - bounds.west) * canvas.width
      const y = (bounds.north - lat) / (bounds.north - bounds.south) * canvas.height
      if (index === 0) context.moveTo(x, y)
      else context.lineTo(x, y)
    })
    context.closePath()
    context.stroke()
  }
  return { canvas, bounds, legend: [{ label: '路线周边统计边界', color }], note: result.warning }
}
