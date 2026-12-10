import {
  BoundingSphere, Cartesian3, Color, ColorGeometryInstanceAttribute, ComponentDatatype, Geometry,
  GeometryAttribute, GeometryAttributes, GeometryInstance, GeometryPipeline, PerInstanceColorAppearance,
  Primitive, PrimitiveType, type Viewer,
} from 'cesium'

export interface DemSurface {
  format: 'hikinggis-dem-grid-v1'
  source_sha256: string
  horizontal_crs: 'EPSG:4326'
  vertical_datum: 'WGS84 ellipsoidal height, metres'
  stride_pixels: 1
  vertices: [number, number, number][]
  triangles: [number, number, number][]
}

/** Validate untrusted local-service data before creating a GPU object. */
export function parseDemSurface(input: unknown, expectedSourceHash: string): DemSurface {
  if (!input || typeof input !== 'object' || Array.isArray(input)) throw new Error('DEM 表面格式无效')
  const grid = input as Record<string, unknown>
  if (grid.format !== 'hikinggis-dem-grid-v1' || grid.horizontal_crs !== 'EPSG:4326' ||
      grid.vertical_datum !== 'WGS84 ellipsoidal height, metres' || grid.stride_pixels !== 1 ||
      typeof grid.source_sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(expectedSourceHash) ||
      grid.source_sha256 !== expectedSourceHash || !Array.isArray(grid.vertices) ||
      grid.vertices.length < 3 || grid.vertices.length > 2_000_000 || !Array.isArray(grid.triangles) ||
      grid.triangles.length < 1 || grid.triangles.length > 4_000_000) throw new Error('DEM 表面与数据源或高程基准不一致')
  const vertices = grid.vertices.map((v): [number, number, number] => {
    if (!Array.isArray(v) || v.length !== 3 || !v.every(Number.isFinite) || v[0] < -180 || v[0] > 180 || v[1] < -90 || v[1] > 90) throw new Error('DEM 网格顶点无效')
    return [v[0], v[1], v[2]]
  })
  const triangles = grid.triangles.map((t): [number, number, number] => {
    if (!Array.isArray(t) || t.length !== 3 || !t.every(i => Number.isInteger(i) && i >= 0 && i < vertices.length) || new Set(t).size !== 3) throw new Error('DEM 网格三角形索引无效')
    return [t[0], t[1], t[2]]
  })
  return { format: 'hikinggis-dem-grid-v1', source_sha256: expectedSourceHash, horizontal_crs: 'EPSG:4326', vertical_datum: 'WGS84 ellipsoidal height, metres', stride_pixels: 1, vertices, triangles }
}

export function createDemSurfaceLayer(viewer: Viewer, data: DemSurface) {
  let primitive: Primitive | undefined
  let disposed = false
  function hide() {
    if (!primitive) return
    const previous = primitive
    primitive = undefined
    if (!viewer.isDestroyed()) {
      const removed = viewer.scene.primitives.remove(previous)
      if ((!removed || !viewer.scene.primitives.destroyPrimitives) && !previous.isDestroyed()) previous.destroy()
      viewer.scene.requestRender()
    } else if (!previous.isDestroyed()) previous.destroy()
  }
  return {
    get visible() { return !!primitive },
    setVisible(visible: boolean) {
      if (disposed || viewer.isDestroyed()) return
      if (!visible) { hide(); return }
      if (primitive) return
      const positions = new Float64Array(data.vertices.length * 3)
      data.vertices.forEach(([lon, lat, height], i) => {
        const point = Cartesian3.fromDegrees(lon, lat, height)
        positions.set([point.x, point.y, point.z], i * 3)
      })
      const attributes = new GeometryAttributes()
      attributes.position = new GeometryAttribute({ componentDatatype: ComponentDatatype.DOUBLE, componentsPerAttribute: 3, values: positions })
      const indices = new Uint32Array(data.triangles.length * 3)
      data.triangles.forEach((t, i) => indices.set(t, i * 3))
      const geometry = GeometryPipeline.computeNormal(new Geometry({ attributes, indices, primitiveType: PrimitiveType.TRIANGLES, boundingSphere: BoundingSphere.fromVertices(Array.from(positions)) }))
      const next = new Primitive({ geometryInstances: new GeometryInstance({ geometry, attributes: { color: ColorGeometryInstanceAttribute.fromColor(Color.fromCssColorString('#8aa777')) } }), appearance: new PerInstanceColorAppearance({ flat: false, translucent: false, closed: false }), asynchronous: false })
      try { viewer.scene.primitives.add(next); primitive = next; viewer.scene.requestRender() }
      catch (error) { if (!next.isDestroyed()) next.destroy(); throw error }
    },
    dispose() { if (!disposed) { disposed = true; hide() } },
  }
}
