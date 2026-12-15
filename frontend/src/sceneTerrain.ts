import type { CatalogProduct, DemCandidate } from './api'
import type { MapBounds } from './routeMap'

export function hasRouteCoverage(candidate: DemCandidate) {
  return (candidate.coverage?.route_coverage_ratio ?? 0) > 0
}

export function automaticDem(candidates: DemCandidate[], products: CatalogProduct[]) {
  const compatible = candidates.filter(candidate =>
    candidate.coverage?.route_coverage_ratio === 1 &&
    candidate.vertical_datum === 'WGS84 ellipsoidal height, metres' &&
    products.some(product => product.dataset_id === candidate.dataset_id && product.status === 'ready' &&
      product.horizontal_crs === 'EPSG:4326' && product.vertical_datum === candidate.vertical_datum &&
      ['hikinggis-dem-grid-v1', 'hikinggis-dem-grid-chunk-v1'].includes(product.format)))
  compatible.sort((a, b) => b.coverage!.aoi_coverage_ratio - a.coverage!.aoi_coverage_ratio)
  if (!compatible.length || (compatible.length > 1 &&
    compatible[0].coverage!.aoi_coverage_ratio === compatible[1].coverage!.aoi_coverage_ratio)) return null
  return compatible[0].dataset_id
}

export function extendMeshBounds(bounds: MapBounds, vertices: readonly [number, number, number][]) {
  for (const [lon, lat] of vertices) {
    bounds.west = Math.min(bounds.west, lon)
    bounds.south = Math.min(bounds.south, lat)
    bounds.east = Math.max(bounds.east, lon)
    bounds.north = Math.max(bounds.north, lat)
  }
}
