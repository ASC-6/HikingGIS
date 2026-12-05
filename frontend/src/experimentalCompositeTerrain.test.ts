import { describe, expect, it, vi } from 'vitest'
import { EllipsoidTerrainProvider, Rectangle } from 'cesium'
import { classifyCompositeTile, createExperimentalCompositeTerrain } from './experimentalCompositeTerrain'

describe('experimental composite terrain', () => {
  it('uses DEM only for a whole available tile; roots and partial tiles fall back', () => {
    const dem = new EllipsoidTerrainProvider()
    vi.spyOn(dem, 'getTileDataAvailable').mockReturnValue(true)
    const tile = dem.tilingScheme.tileXYToRectangle(5, 1, 2)
    expect(classifyCompositeTile(dem, tile, 5, 1, 2)).toBe('dem')
    expect(classifyCompositeTile(dem, tile, 1, 0, 0)).toBe('ellipsoid')
    const partial = new Rectangle(tile.west, tile.south, (tile.west + tile.east) / 2, tile.north)
    expect(classifyCompositeTile(dem, partial, 5, 1, 2)).toBe('ellipsoid')
    vi.spyOn(dem, 'getTileDataAvailable').mockReturnValue(false)
    expect(classifyCompositeTile(dem, tile, 5, 1, 2)).toBe('ellipsoid')
  })

  it('keeps fallback tiles and their children available without exposing DEM sample availability', async () => {
    const dem = new EllipsoidTerrainProvider()
    vi.spyOn(dem, 'getTileDataAvailable').mockReturnValue(false)
    const bounds = dem.tilingScheme.tileXYToRectangle(5, 1, 2)
    const composite = createExperimentalCompositeTerrain(dem, bounds, { verifiedNoDataFree: true, onDemFailure: vi.fn() })
    expect(composite.availability).toBeUndefined()
    expect(composite.getTileDataAvailable(1, 0, 0)).toBe(true)
    expect(composite.getTileDataAvailable(5, 1, 2)).toBe(true)
    const root = await composite.requestTileGeometry(1, 0, 0)
    expect(root?.isChildAvailable(1, 0, 2, 0)).toBe(true)
  })

  it('reports a DEM request failure before rendering ellipsoid fallback', async () => {
    const dem = new EllipsoidTerrainProvider()
    vi.spyOn(dem, 'getTileDataAvailable').mockReturnValue(true)
    vi.spyOn(dem, 'requestTileGeometry').mockRejectedValue(new Error('tile unavailable'))
    const report = vi.fn()
    const bounds = dem.tilingScheme.tileXYToRectangle(5, 1, 2)
    const composite = createExperimentalCompositeTerrain(dem, bounds, { verifiedNoDataFree: true, onDemFailure: report })
    expect(await composite.requestTileGeometry(5, 1, 2)).toBeDefined()
    expect(report).toHaveBeenCalledOnce()
  })

  it('requires verified NoData-free input', () => {
    const dem = new EllipsoidTerrainProvider()
    expect(() => createExperimentalCompositeTerrain(dem, Rectangle.MAX_VALUE,
      { verifiedNoDataFree: false, onDemFailure: vi.fn() })).toThrow('NoData')
  })
})
