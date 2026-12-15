import { Cartesian3, HeadingPitchRange, Matrix4, Transforms, type Viewer } from 'cesium'
import type { MapBounds } from './routeMap'
import type { DemSurface } from './demSurfaceLayer'

// Frame the native relief in a local ENU frame, fitting both frustum axes.
// Only the camera changes when the user selects the intersection.
export function fitLocalGrid(viewer: Viewer, surface: DemSurface, bounds: MapBounds) {
  const { camera, canvas } = viewer
  const { west, south, east, north } = bounds
  const contains = ([lon, lat]: number[]) => lon >= west && lon <= east && lat >= south && lat <= north
  let low = Infinity, high = -Infinity
  for (const v of surface.vertices) if (contains(v)) {
    low = Math.min(low, v[2]); high = Math.max(high, v[2])
  }
  if (low > high) return false
  viewer.resize()
  const centre = Cartesian3.fromDegrees((west + east) / 2, (north + south) / 2, (low + high) / 2)
  const inverse = Matrix4.inverseTransformation(Transforms.eastNorthUpToFixedFrame(centre), new Matrix4())
  const tilt = 68 * Math.PI / 180
  const up = Math.sin(tilt), forward = Math.cos(tilt)
  const projection = camera.frustum.projectionMatrix
  if (!canvas.clientHeight || !canvas.clientWidth || !Number.isFinite(projection[5])) return false
  let distance = 150
  const point = new Cartesian3()
  function include(lon: number, lat: number, altitude: number) {
    Cartesian3.fromDegrees(lon, lat, altitude, undefined, point)
    const { x, y, z } = Matrix4.multiplyByPoint(inverse, point, point)
    const depth = y * forward - z * up
    distance = Math.max(distance, 1.14 * Math.max(Math.abs(x) * projection[0],
      Math.abs(y * up + z * forward) * projection[5]) - depth)
  }
  for (const v of surface.vertices) if (contains(v)) include(...v)
  for (const lon of [west, east]) for (const lat of [south, north]) include(lon, lat, (low + high) / 2)
  camera.cancelFlight()
  camera.lookAt(centre, new HeadingPitchRange(0, -tilt, distance))
  camera.lookAtTransform(Matrix4.IDENTITY)
  viewer.scene.requestRender()
  return true
}
