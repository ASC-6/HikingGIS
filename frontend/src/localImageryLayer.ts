import { Rectangle, SingleTileImageryProvider, type ImageryLayer, type Viewer } from 'cesium'

export interface ImageryBounds { west: number; south: number; east: number; north: number }

/** Local RGBA image draped over the ellipsoid; it does not texture DEM primitives. */
export function createLocalImageryLayer(viewer: Viewer) {
  let layer: ImageryLayer | undefined
  let disposed = false
  let generation = 0
  let visible = true
  let opacity = .75
  return {
    async replace(url: string, bounds: ImageryBounds) {
      const values = [bounds.west, bounds.south, bounds.east, bounds.north]
      if (!values.every(Number.isFinite) || bounds.west < -180 || bounds.east > 180 ||
          bounds.south < -90 || bounds.north > 90 || bounds.west >= bounds.east || bounds.south >= bounds.north) {
        throw new Error('影像范围无效')
      }
      const version = ++generation
      const provider = await SingleTileImageryProvider.fromUrl(url, {
        rectangle: Rectangle.fromDegrees(bounds.west, bounds.south, bounds.east, bounds.north),
      })
      if (disposed || viewer.isDestroyed() || version !== generation) return
      // Only replace after the candidate has loaded; on failure the old layer remains.
      const next = viewer.imageryLayers.addImageryProvider(provider)
      next.alpha = opacity; next.show = visible
      const previous = layer
      layer = next
      if (previous) viewer.imageryLayers.remove(previous, true)
      viewer.scene.requestRender()
    },
    setVisible(value: boolean) {
      visible = value
      if (layer && !disposed && !viewer.isDestroyed()) { layer.show = value; viewer.scene.requestRender() }
    },
    setOpacity(value: number) {
      if (!Number.isFinite(value) || value < 0 || value > 1) throw new Error('透明度必须为 0 至 1')
      opacity = value
      if (layer && !disposed && !viewer.isDestroyed()) { layer.alpha = value; viewer.scene.requestRender() }
    },
    dispose() {
      if (disposed) return
      disposed = true; generation++
      if (layer && !viewer.isDestroyed()) { viewer.imageryLayers.remove(layer, true); viewer.scene.requestRender() }
      layer = undefined
    },
  }
}
