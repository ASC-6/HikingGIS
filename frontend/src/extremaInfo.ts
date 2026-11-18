import type { ProfilePoint } from './api'

export function locationUnavailableReason(point: ProfilePoint): string | null {
  const source = point.location
  if (!source) return '缺少距离位置溯源，请重新加载路线'
  if (!Number.isFinite(point.lon) || !Number.isFinite(point.lat) || Math.abs(point.lon) > 180 || Math.abs(point.lat) > 90) return '轨迹坐标无效'
  if (source.segment_index !== point.segment_index) return '轨迹段不一致'
  if (![source.segment_distance_m, source.segment_start_m, source.segment_end_m, source.left_distance_m, source.right_distance_m, source.fraction, point.distance_m].every(Number.isFinite)
    || source.segment_distance_m < 0 || source.segment_end_m < source.segment_start_m
    || Math.abs(source.segment_start_m + source.segment_distance_m - point.distance_m) > 1e-6
    || point.distance_m > source.segment_end_m + 1e-6
    || source.left_distance_m > source.segment_distance_m + 1e-6 || source.right_distance_m < source.segment_distance_m - 1e-6
    || !Number.isInteger(source.left_point_index) || !Number.isInteger(source.right_point_index) || source.left_point_index < 0 || source.right_point_index < source.left_point_index
    || source.fraction < 0 || source.fraction > 1) return '距离位置索引无效'
  if (!['original_point', 'geodesic_interpolation'].includes(source.method)) return '未知位置映射方法'
  return null
}

export function extremaLocationNote(point: ProfilePoint) {
  const reason = locationUnavailableReason(point)
  if (reason) return `坐标不可用：${reason}。`
  return point.location!.method === 'original_point'
    ? '坐标对应同段原始 GPX 点的位置；GPS 海拔经中值滤波，非 DEM 高程。'
    : '坐标由同段相邻 GPX 点按距离测地线插值；GPS 海拔经中值滤波，非原始点实测海拔或 DEM 高程。'
}

export function extremaInfo(point: ProfilePoint) {
  const unavailable = locationUnavailableReason(point)
  return [
    ['GPS 海拔', point.elevation_m !== null && Number.isFinite(point.elevation_m) ? `${point.elevation_m.toFixed(1)} m` : '不可用'],
    ['距起点', Number.isFinite(point.distance_m) ? `${(point.distance_m / 1000).toFixed(3)} km` : '不可用'],
    ['所在轨迹段', Number.isInteger(point.segment_index) && point.segment_index >= 0 ? `第 ${point.segment_index + 1} 段` : '暂无'],
    ['经度', unavailable ? '坐标不可用' : `${point.lon.toFixed(6)}°`],
    ['纬度', unavailable ? '坐标不可用' : `${point.lat.toFixed(6)}°`],
  ]
}
