import type { MapBounds } from './routeMap'
import { localImageryUrl, type AlignedLayer } from './api'

export function checkLayer(layer: AlignedLayer, dataset: string, sha: string | null, other?: AlignedLayer | null) {
  const { width, height, display_bounds: b, display_transform: t } = layer
  if (layer.dataset_id !== dataset || layer.dem_sha256 !== sha || !/^[a-f0-9]{64}$/.test(layer.grid_sha256) ||
      !/^[a-f0-9]{64}$/.test(layer.key) || layer.image_url !== '/api/imagery/aligned/' + layer.key + '.png' ||
      layer.display_crs !== 'EPSG:4326' || !Number.isInteger(width) || !Number.isInteger(height) ||
      width <= 0 || height <= 0 || Math.max(width, height) > 4096 || width * height > 4000000 ||
      !(layer.intersection_pixels > 0 && layer.intersection_pixels <= layer.valid_dem_pixels &&
        layer.valid_dem_pixels <= width * height) || !(b.west >= -180 && b.east <= 180 && b.west < b.east &&
        b.south >= -90 && b.north <= 90 && b.south < b.north) ||
      ![t[0] * width + b.west - b.east, t[1], t[2] - b.west, t[3], t[4] * height + b.north - b.south,
        t[5] - b.north].every(n => Math.abs(n) < 1e-8)) throw new Error('显示网格或 DEM 指纹不一致，已保留先前地表。')
  if (other && (other.grid_sha256 !== layer.grid_sha256 || other.width !== width || other.height !== height ||
      other.crs !== layer.crs || other.transform.some((n, i) => layer.transform[i] !== n) ||
      other.display_transform.some((n, i) => t[i] !== n))) throw new Error('分类与影像模板不同，无法叠加。')
}

export async function decodedGrid(layer: AlignedLayer) {
  const img = new Image()
  img.crossOrigin = 'anonymous'
  img.src = localImageryUrl(layer.image_url)
  await img.decode()
  if (img.naturalWidth !== layer.width || img.naturalHeight !== layer.height) throw new Error('分类网格行列数不符。')
  const canvas = document.createElement('canvas')
  canvas.width = layer.width
  canvas.height = layer.height
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  if (!ctx) throw new Error('浏览器无法解码分类纹理。')
  ctx.imageSmoothingEnabled = false
  ctx.drawImage(img, 0, 0)
  return canvas
}

export type SurfaceMode = 'dem' | 'rgb' | 'cover' | 'compare'
export const surfaceModes = [
  { id: 'dem', label: 'DEM' }, { id: 'rgb', label: '真彩' },
  { id: 'cover', label: '分类' }, { id: 'compare', label: '对照' },
] as const

export function cellAt(b: MapBounds, w: number, h: number, lon: number, lat: number) {
  const col = Math.floor((lon - b.west) * w / (b.east - b.west))
  const row = Math.floor((b.north - lat) * h / (b.north - b.south))
  return col >= 0 && row >= 0 && col < w && row < h ? { row, col } : null
}
