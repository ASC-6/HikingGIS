import { describe, expect, it, vi } from 'vitest'
import { Cartesian3, Resource, type MaterialAppearance, type Primitive, type Viewer } from 'cesium'
import { buildTexturedDemGeometry, createTexturedDemSurfaceLayer, geographicTextureCoordinates, geographicTextureTransform } from './texturedDemSurfaceLayer'
import type { DemSurface } from './demSurfaceLayer'

const bounds = { west: 110, south: 20, east: 112, north: 24 }
const grid: DemSurface = {
  format: 'hikinggis-dem-grid-v1', source_sha256: 'a'.repeat(64), horizontal_crs: 'EPSG:4326',
  vertical_datum: 'WGS84 ellipsoidal height, metres', stride_pixels: 1,
  vertices: [[110, 20, 0], [112, 20, 100], [110, 24, 200], [112, 24, 300]],
  triangles: [[0, 1, 2], [1, 3, 2]],
}

describe('影像纹理与 DEM 地理配准', () => {
  it('将图像四角映射到正确的地理角点，不钳制范围外坐标', () => {
    expect(geographicTextureCoordinates(110, 20, bounds)).toEqual([0, 0])
    expect(geographicTextureCoordinates(112, 24, bounds)).toEqual([1, 1])
    expect(geographicTextureCoordinates(111, 22, bounds)).toEqual([.5, .5])
    expect(geographicTextureCoordinates(109, 25, bounds)).toEqual([-.5, 1.25])
    expect(() => geographicTextureCoordinates(111, 22, { ...bounds, east: 110 })).toThrow()
  })
  it('保留源顶点高程、三角面拓扑、真实 0 米与数据缺口', () => {
    const geometry = buildTexturedDemGeometry(grid, bounds)
    expect(Array.from(geometry.indices!)).toEqual([0, 1, 2, 1, 3, 2])
    expect(Array.from(geometry.attributes.st!.values)).toEqual([0, 0, 1, 0, 0, 1, 1, 1])
    const cart = Cartesian3.fromDegrees(110, 20, 0)
    expect(Array.from(geometry.attributes.position!.values).slice(0, 3)).toEqual([cart.x, cart.y, cart.z])
    const hole = buildTexturedDemGeometry({ ...grid, triangles: [[0, 1, 2]] }, bounds)
    expect(Array.from(hole.indices!)).toEqual([0, 1, 2])
  })
  it('拒绝不相交的本地影像', () => {
    expect(() => buildTexturedDemGeometry(grid, { west: -10, east: -9, south: 0, north: 1 })).toThrow('不相交')
  })
  it('拒绝外部影像并在下载失败或异步完成后释放时保留旧图层', async () => {
    const add = vi.fn(), remove = vi.fn()
    const viewer = { isDestroyed: () => false, scene: { requestRender: vi.fn(), primitives: { add, remove } } } as unknown as Viewer
    const layer = createTexturedDemSurfaceLayer(viewer, grid)
    await expect(layer.replace('https://example.com/route.png', bounds)).rejects.toThrow('本机')
    const loader = vi.spyOn(Resource, 'fetchImage').mockRejectedValueOnce(new Error('读取失败'))
    await expect(layer.replace('http://localhost:8000/image', bounds)).rejects.toThrow('读取失败')
    expect(add).not.toHaveBeenCalled(); expect(remove).not.toHaveBeenCalled()
    let complete!: (image: HTMLImageElement) => void
    loader.mockImplementationOnce(() => new Promise(resolve => { complete = resolve }))
    const pending = layer.replace('http://localhost:8000/image', bounds)
    layer.dispose(); complete({} as HTMLImageElement)
    expect(await pending).toBe(false)
    expect(add).not.toHaveBeenCalled(); expect(remove).not.toHaveBeenCalled()
    loader.mockRestore()
  })
  it('地表纹理复用同一网格，影像失败时保留叠加，离场释放材质', async () => {
    const add = vi.fn<(item: Primitive) => void>()
    const remove = vi.fn((item: Primitive) => { item.destroy(); return true })
    let next!:()=>void
    const viewer = { isDestroyed: () => false, scene: { requestRender: vi.fn(),
      postRender: { addEventListener(cb:()=>void){ next=cb; return ()=>{} } },
      primitives: { add, remove, destroyPrimitives: true } } } as unknown as Viewer
    const layer = createTexturedDemSurfaceLayer(viewer, grid)
    // The Node test runs without the browser constructors used by Cesium's uniform type checks.
    for (const name of ['HTMLCanvasElement', 'HTMLImageElement', 'ImageBitmap', 'OffscreenCanvas']) {
      vi.stubGlobal(name, class {})
    }
    const loader = vi.spyOn(Resource, 'fetchImage').mockResolvedValue({} as HTMLImageElement)
    const url = 'http://localhost:8000/image'
    try {
      expect(await layer.replace(url, bounds)).toBe(true)
      const first = (add.mock.calls[0][0].appearance as MaterialAppearance).material
      const canvas = new globalThis.HTMLCanvasElement()
      canvas.width = canvas.height = 16
      layer.setOverlay(canvas, bounds)
      layer.setOverlayOpacity(.65)
      expect(first.uniforms.analysisOpacity).toBe(0)
      next()
      expect(first.uniforms.analysisOpacity).toBe(.65)
      expect(first.uniforms.analysisImage).toBe(canvas)
      const cover = new globalThis.HTMLCanvasElement(), field = new globalThis.HTMLCanvasElement()
      cover.width = cover.height = field.width = field.height = 16
      layer.setCover(cover, bounds)
      layer.setCoverOpacity(.55)
      next()
      layer.setFactor(field, bounds)
      layer.setFactorOpacity(.8)
      next()
      expect(first.uniforms.coverImage).toBe(cover)
      expect(first.uniforms.factorImage).toBe(field)
      expect(first.uniforms.analysisImage).toBe(canvas)
      expect(first.uniforms.factorOpacity).toBe(.8)
      expect(first.uniforms.coverOpacity).toBe(.55)
      layer.clearFactor()
      expect(first.uniforms.factorOpacity).toBe(0)
      expect(first.uniforms.coverOpacity).toBe(.55)
      expect(first.uniforms.analysisOpacity).toBe(.65)
      loader.mockRejectedValueOnce(new Error('读取失败'))
      await expect(layer.replace(url, bounds)).rejects.toThrow('读取失败')
      expect(first.isDestroyed()).toBe(false)
      expect(await layer.replace(url, bounds)).toBe(true)
      expect(add).toHaveBeenCalledTimes(1)
      expect(first.uniforms.analysisImage).toBe(canvas)
      expect(first.uniforms.analysisOpacity).toBe(.65)
      layer.dispose()
      expect(first.isDestroyed()).toBe(true)
    } finally {
      layer.dispose()
      loader.mockRestore()
      vi.unstubAllGlobals()
    }
  })
  it('将两个地理范围转换到同一网格 UV，保留像元方向', () => {
    const transform = geographicTextureTransform(bounds, { west: 109, east: 113, south: 22, north: 24 })
    expect([transform.x, transform.y, transform.z, transform.w]).toEqual([.5, 2, .25, -1])
  })
})
