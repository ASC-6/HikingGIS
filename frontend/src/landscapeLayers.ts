import type { LandscapeGrid, LandscapeViewshed } from './api'
import type { MapBounds } from './routeMap'

export type RasterField = 'slope_deg' | 'aspect_deg' | 'hillshade' | 'relief_m' | 'viewshed'
export interface RasterLayer {
  url: string
  bounds: MapBounds
  categorical: boolean
  legend: Array<{ label: string; color: string; code?: number }>
  legendLayout?: 'worldcover'
  note: string
}

type Color = [number, number, number]
const directions = ['北', '东北', '东', '东南', '南', '西南', '西', '西北']
const directionColors: Color[] = [
  [62, 103, 197], [78, 166, 207], [52, 171, 128], [140, 178, 57],
  [229, 189, 62], [226, 121, 64], [197, 74, 102], [130, 88, 182],
]
const visible: Color = [47, 156, 102]
const hidden: Color = [201, 104, 77]
const unknown: Color = [144, 151, 149]
const sceneHidden: Color = [108, 112, 119]
const sceneUnknown: Color = [224, 166, 59]

export function sceneViewshedColor(value: number | null): Color | null {
  return value === 1 ? visible : value === 0 ? sceneHidden : value === -2 ? sceneUnknown : null
}

export function geographicBounds(crs: string, bounds: MapBounds) {
  const { west, south, east, north } = bounds
  if (crs !== 'EPSG:4326' || ![west, south, east, north].every(Number.isFinite) ||
    !(west >= -180 && west < east && east <= 180 && south >= -90 && south < north && north <= 90)) {
    throw new Error('地图需要有效的 EPSG:4326 经纬度范围。')
  }
  return bounds
}

export function northUpGrid(grid: LandscapeGrid, rows: (number | null)[][]) {
  const { width, height, bounds_wgs84: bounds, transform } = grid
  geographicBounds(grid.horizontal_crs, bounds)
  if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1 ||
    width * height > 2_000_000 || rows.length !== height || rows.some(row => row.length !== width)) {
    throw new Error('分析栅格尺寸无效或超出显示预算。')
  }
  const [a, b, c, d, e, f] = transform ?? []
  if (!(a > 0 && e < 0 && b === 0 && d === 0) ||
    [[c, bounds.west], [f, bounds.north], [c + a * width, bounds.east], [f + e * height, bounds.south]]
      .some(([actual, expected]) => !Number.isFinite(actual) || Math.abs(actual - expected) > 1e-8)) {
    throw new Error('当前栅格仿射变换与北向地图范围不一致。')
  }
  return bounds
}

function ramp(field: RasterField, fraction: number): Color {
  if (field === 'hillshade') {
    const shade = Math.round(fraction * 255)
    return [shade, shade, shade]
  }
  return [Math.round(45 + 200 * fraction), Math.round(135 + 55 * (1 - Math.abs(2 * fraction - 1))), Math.round(120 - 85 * fraction)]
}

export function rasterColor(value: number | null, field: RasterField, min: number, max: number): Color | null {
  if (value === null || !Number.isFinite(value)) return null
  if (field === 'viewshed') return value === 1 ? visible : value === 0 ? hidden : value === -2 ? unknown : null
  if (field === 'aspect_deg') return directionColors[Math.floor((value + 22.5) / 45) % 8]
  return ramp(field, Math.max(0, Math.min(1, (value - min) / (max - min || 1))))
}

function cssColor(color: Color) {
  return `rgb(${color.join(' ')})`
}

export function rasterCanvas(grid: LandscapeGrid, rows: (number | null)[][], field: RasterField, unit: string, scene = false) {
  const bounds = northUpGrid(grid, rows)
  const canvas = document.createElement('canvas')
  canvas.width = grid.width; canvas.height = grid.height
  const context = canvas.getContext('2d')
  if (!context) throw new Error('浏览器无法显示分析栅格。')
  let min = Infinity, max = -Infinity
  for (const row of rows) for (const value of row) {
    if (value !== null && Number.isFinite(value)) {
      min = Math.min(min, value)
      max = Math.max(max, value)
    }
  }
  const image = context.createImageData(grid.width, grid.height)
  rows.forEach((row, y) => row.forEach((value, x) => {
    const color = scene ? sceneViewshedColor(value) : rasterColor(value, field, min, max)
    if (color) image.data.set([...color, 255], (y * grid.width + x) * 4)
  }))
  context.putImageData(image, 0, 0)
  const categorical = field === 'viewshed' || field === 'aspect_deg'
  let note = '透明区域无有效像元。'
  if (field === 'aspect_deg') note = '按顺时针从北分类，每组 45°。平坦或无效像元透明。'
  if (field === 'viewshed') note = '透明区域在分析半径外；标记为实际采样像元中心。'
  if (field === 'hillshade') note = '模拟光照，灰度 0–255，方位角 315°、高度角 45°。不代表观测阴影。'
  if (field === 'relief_m') note = '每个像元取 3×3 窗口内的高程极差，单位为米。'
  const values = min === max ? [min] : [min, (min + max) / 2, max]
  // Keep neighbouring ticks distinct for a narrow DEM value range.
  let decimals = 1
  while (decimals < 6 && new Set(values.map(v => v.toFixed(decimals))).size < values.length) decimals++
  const legend = field === 'aspect_deg' ? directions.map((label, index) => ({ label, color: cssColor(directionColors[index]) })) :
    field === 'viewshed' ? [{ label: '可视', color: cssColor(visible) }, { label: '不可视', color: cssColor(scene ? sceneHidden : hidden) }, { label: '未知', color: cssColor(scene ? sceneUnknown : unknown) }] :
      values.filter(Number.isFinite).map(value => ({ label: `${value.toFixed(decimals)} ${unit}`.trim(), color: cssColor(ramp(field, (value - min) / (max - min || 1))) }))
  return { canvas, bounds, categorical, note, legend }
}

export function analysisRaster(grid: LandscapeGrid, rows: (number | null)[][], field: RasterField, unit: string): RasterLayer {
  const { canvas, ...layer } = rasterCanvas(grid, rows, field, unit)
  return { ...layer, url: canvas.toDataURL('image/png') }
}

export function sceneViewshedRaster(result: Omit<LandscapeViewshed, 'area_m2'>) {
  return rasterCanvas(result, result.cells, 'viewshed', '', true)
}

export function viewshedObserver(result: Pick<LandscapeViewshed, 'transform' | 'observer_cell' | 'parameters'>) {
  const [row, col] = result.observer_cell
  const [a, , c, , e, f] = result.transform
  return { lon: c + (col + .5) * a, lat: f + (row + .5) * e, radius: result.parameters.radius_m }
}

/** Spherical direct formula for a display outline. The raster remains authoritative. */
export function radiusOutline(lon: number, lat: number, metres: number): [number, number][] {
  const rad = Math.PI / 180
  const distance = metres / 6371008.8
  const origin = lat * rad
  return Array.from({ length: 64 }, (_, index) => {
    const bearing = index * Math.PI / 32
    const north = Math.asin(Math.sin(origin) * Math.cos(distance) + Math.cos(origin) * Math.sin(distance) * Math.cos(bearing))
    const east = Math.atan2(Math.sin(bearing) * Math.sin(distance) * Math.cos(origin), Math.cos(distance) - Math.sin(origin) * Math.sin(north))
    return [lon + east / rad, north / rad]
  })
}
