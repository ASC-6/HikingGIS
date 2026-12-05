/** Experimental only: a fail-closed tile router, not an accepted terrain service.
 *
 * The ellipsoid is a visual fallback, never a DEM elevation.  Queries must use
 * the validated DEM separately; sampleTerrainMostDetailed is intentionally not
 * supported because ellipsoid zero must not be confused with measured terrain.
 */
import { EllipsoidTerrainProvider, Rectangle, type Request, type TerrainProvider } from 'cesium'

export type CompositeTileKind = 'dem' | 'ellipsoid'

/** Only whole tiles within a NoData-free verified DEM may be sent to the DEM provider. */
export function classifyCompositeTile(
  provider: TerrainProvider,
  bounds: Rectangle,
  x: number,
  y: number,
  level: number,
): CompositeTileKind {
  const rect = provider.tilingScheme.tileXYToRectangle(x, y, level)
  if (rect.west < bounds.west || rect.south < bounds.south || rect.east > bounds.east || rect.north > bounds.north) return 'ellipsoid'
  return provider.getTileDataAvailable(x, y, level) === true ? 'dem' : 'ellipsoid'
}

export function createExperimentalCompositeTerrain(
  dem: TerrainProvider,
  bounds: Rectangle,
  options: { verifiedNoDataFree: boolean; onDemFailure: (error: unknown) => void },
) {
  if (!options.verifiedNoDataFree) throw new Error('仅支持已验证无 NoData 的覆盖区域')
  if (dem.hasWaterMask || dem.hasVertexNormals) throw new Error('实验复合地形不支持水体掩膜或顶点法线')
  const ellipsoid = new EllipsoidTerrainProvider({ tilingScheme: dem.tilingScheme })
  return {
    get errorEvent() { return dem.errorEvent },
    get credit() { return dem.credit },
    get tilingScheme() { return dem.tilingScheme },
    hasWaterMask: false,
    hasVertexNormals: false,
    // Prevent generic MostDetailed queries from returning ellipsoid zero as DEM.
    availability: undefined,
    getLevelMaximumGeometricError(level: number) { return dem.getLevelMaximumGeometricError(level) },
    getTileDataAvailable(x: number, y: number, level: number) { void x; void y; void level; return true },
    loadTileDataAvailability(x: number, y: number, level: number) { void x; void y; void level; return undefined },
    requestTileGeometry(x: number, y: number, level: number, request?: Request) {
      if (classifyCompositeTile(dem, bounds, x, y, level) === 'ellipsoid') {
        return ellipsoid.requestTileGeometry(x, y, level, request)
      }
      const result = dem.requestTileGeometry(x, y, level, request)
      if (!result) return undefined // Cesium retries throttled requests.
      return result.catch(error => {
        options.onDemFailure(error)
        const fallback = ellipsoid.requestTileGeometry(x, y, level, request)
        if (!fallback) throw error
        return fallback
      })
    },
  }
}
