
import { Cartesian3, Cartesian4, Matrix4, Math as CMath, type Viewer } from 'cesium'
import type { MapBounds } from './routeMap'
import { mercatorBounds, mercatorY, visibleTiandituTiles } from './tiandituRouteMap'
import { createViewTiles } from './viewTiles'

// Only the intersection of the visible globe and the current mesh. Convert
// Mercator rows to geographic rows before using the mesh's lon/lat UVs.
export function meshBasemap(viewer: Viewer, bounds: MapBounds, vertices: readonly [number, number, number][], key: string,
  install: (canvas: HTMLCanvasElement | null, b: MapBounds, partial: boolean) => void) {
  let release: (() => void) | undefined
  function update() {
    release?.()
    const rect = viewer.camera.computeViewRectangle()
    if (!rect) return
    const b = {
      west: Math.max(bounds.west, CMath.toDegrees(rect.west)),
      east: Math.min(bounds.east, CMath.toDegrees(rect.east)),
      south: Math.max(bounds.south, CMath.toDegrees(rect.south)),
      north: Math.min(bounds.north, CMath.toDegrees(rect.north)),
    }
    // computeViewRectangle intersects the ellipsoid. In an oblique view the
    // near slope lies outside that footprint. Include vertices in clip space.
    const matrix = Matrix4.multiply(viewer.camera.frustum.projectionMatrix, viewer.camera.viewMatrix, new Matrix4())
    const point = new Cartesian3(), clip = new Cartesian4()
    for (const [lon, lat, height] of vertices) {
      Cartesian3.fromDegrees(lon, lat, height, undefined, point)
      Cartesian4.fromElements(point.x, point.y, point.z, 1, clip)
      Matrix4.multiplyByVector(matrix, clip, clip)
      if (clip.w <= 0 || Math.abs(clip.x) > clip.w * 1.08 || Math.abs(clip.y) > clip.w * 1.08) continue
      b.west = Math.min(b.west, lon)
      b.east = Math.max(b.east, lon)
      b.south = Math.min(b.south, lat)
      b.north = Math.max(b.north, lat)
    }
    const area = mercatorBounds(b)
    if (!area) return
    const tiles = visibleTiandituTiles(area, { x: 0, y: 0, w: 1000, h: area.height / area.width * 1000 },
      Math.min(1536, viewer.canvas.clientWidth))
    if (!tiles.length) return
    let generation = 0
    let timer: ReturnType<typeof setTimeout>
    const layer = createViewTiles(key, (loaded, missing, info) => {
      const ticket = ++generation
      clearTimeout(timer)
      timer = setTimeout(async () => {
        if (!loaded.length) {
          if (info.settled && missing) install(null, bounds, true)
          return
        }
        try {
          const images = await Promise.all(loaded.map(async t => {
            const image = new Image()
            image.src = t.url
            await image.decode()
            return { t, image }
          }))
          if (ticket !== generation) return
          const scale = Math.min(256 / tiles[0].size, 2.048, 2.048 * area.width / area.height)
          const planar = document.createElement('canvas')
          planar.width = Math.max(1, Math.ceil(1000 * scale))
          planar.height = Math.max(1, Math.ceil(1000 * scale * area.height / area.width))
          const ctx = planar.getContext('2d')!
          for (const { t, image } of images) {
            ctx.drawImage(image, t.x * scale, t.y * scale, t.size * scale + .5, t.size * scale + .5)
          }
          const out = document.createElement('canvas')
          out.width = planar.width
          out.height = planar.height
          const dst = out.getContext('2d')!
          for (let row = 0; row < out.height; row++) {
            const lat = b.north - (b.north - b.south) * (row + .5) / out.height
            const y = (mercatorY(lat) - area.top) / area.height * out.height
            dst.drawImage(planar, 0, Math.floor(y), out.width, 1, 0, row, out.width, 1)
          }
          install(out, b, !!missing || loaded.length < tiles.length)
        } catch { if (ticket === generation) install(null, bounds, true) }
      }, 160)
    })
    release = () => { generation++; clearTimeout(timer); layer.dispose() }
    layer.update(tiles)
  }
  let debounce: ReturnType<typeof setTimeout>
  function schedule() {
    clearTimeout(debounce)
    debounce = setTimeout(update, 200)
  }
  const resize = new ResizeObserver(schedule)
  resize.observe(viewer.canvas)
  const remove = viewer.camera.moveEnd.addEventListener(schedule)
  return () => { resize.disconnect(); clearTimeout(debounce); remove(); release?.() }
}
