import { describe, expect, it, vi } from 'vitest'
import { SingleTileImageryProvider, type Viewer } from 'cesium'
import { createLocalImageryLayer } from './localImageryLayer'

const bounds = { west: 1, south: 2, east: 3, north: 4 }
function scene() {
  const layers: Array<{ alpha: number; show: boolean }> = []
  const viewer = {
    isDestroyed: () => false,
    imageryLayers: {
      addImageryProvider: () => { const layer = { alpha: 1, show: true }; layers.push(layer); return layer },
      remove: (item: { alpha: number; show: boolean }) => { layers.splice(layers.indexOf(item), 1); return true },
    },
    scene: { requestRender: vi.fn() },
  } as unknown as Viewer
  return { viewer, layers }
}

describe('本地影像图层', () => {
  it('控制显示透明度并在候选加载失败时保留原图', async () => {
    const { viewer, layers } = scene()
    const load = vi.spyOn(SingleTileImageryProvider, 'fromUrl').mockResolvedValue({} as SingleTileImageryProvider)
    const layer = createLocalImageryLayer(viewer)
    await layer.replace('/image', bounds)
    expect(layers).toHaveLength(1)
    layer.setOpacity(.4); layer.setVisible(false)
    expect(layers[0]).toMatchObject({ alpha: .4, show: false })
    load.mockRejectedValueOnce(new Error('bad image'))
    await expect(layer.replace('/broken', bounds)).rejects.toThrow('bad image')
    expect(layers).toHaveLength(1)
    layer.dispose()
    expect(layers).toHaveLength(0)
    load.mockRestore()
  })
  it('拒绝无效范围且销毁后不添加异步完成的影像', async () => {
    const { viewer, layers } = scene()
    let resolve!: (value: SingleTileImageryProvider) => void
    const load = vi.spyOn(SingleTileImageryProvider, 'fromUrl').mockImplementation(() => new Promise(r => { resolve = r }))
    const layer = createLocalImageryLayer(viewer)
    await expect(layer.replace('/image', { ...bounds, east: 0 })).rejects.toThrow('影像范围无效')
    const pending = layer.replace('/image', bounds)
    layer.dispose(); resolve({} as SingleTileImageryProvider)
    await pending
    expect(layers).toHaveLength(0)
    load.mockRestore()
  })
})
