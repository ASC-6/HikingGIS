import {
  BoundingSphere, Cartesian3, Color, ColorGeometryInstanceAttribute, ComponentDatatype, Geometry,
  GeometryAttribute, GeometryAttributes, GeometryInstance, PerInstanceColorAppearance, Primitive, PrimitiveType,
  type Viewer,
} from 'cesium'

/** Heights in this format are already WGS84 ellipsoidal metres, not GPS or EGM2008 heights. */
export interface TinData {
  vertices: [number, number, number][]
  triangles: [number, number, number][]
  stats: { vertexCount: number; triangleCount: number; samplingStridePixels: number; source: string; resolution: string }
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('TIN 数据格式无效')
  return value as Record<string, unknown>
}

/** Validate data fetched from the local service before allocating GPU resources. */
export function parseTin(document: unknown, metadata: unknown): TinData {
  const data = record(document)
  const meta = record(metadata)
  const vertices = data.vertices_lon_lat_ellipsoidal_m
  const triangles = data.triangles
  if (data.format !== 'hikinggis-tin-v1' || !Array.isArray(vertices) || !Array.isArray(triangles) ||
      vertices.length < 3 || vertices.length > 200_000 || triangles.length === 0 || triangles.length > 400_000) {
    throw new Error('TIN 顶点或三角形数据无效')
  }
  if (meta.vertical_datum !== 'WGS84 ellipsoidal height, metres' ||
      meta.vertex_count !== vertices.length || meta.triangle_count !== triangles.length ||
      !Number.isInteger(meta.sampling_stride_pixels) || Number(meta.sampling_stride_pixels) < 1 ||
      typeof meta.source !== 'string' || typeof meta.nominal_source_resolution !== 'string') {
    throw new Error('TIN 元数据与实际数据不一致，或高程基准未知')
  }
  const parsedVertices = vertices.map((value): [number, number, number] => {
    if (!Array.isArray(value) || value.length !== 3 || !value.every(Number.isFinite) ||
        value[0] < -180 || value[0] > 180 || value[1] < -90 || value[1] > 90) {
      throw new Error('TIN 顶点坐标或高程无效')
    }
    return [value[0], value[1], value[2]]
  })
  const parsedTriangles = triangles.map((value): [number, number, number] => {
    if (!Array.isArray(value) || value.length !== 3 ||
        !value.every(i => Number.isInteger(i) && i >= 0 && i < vertices.length) || new Set(value).size !== 3) {
      throw new Error('TIN 三角形索引无效')
    }
    return [value[0], value[1], value[2]]
  })
  return { vertices: parsedVertices, triangles: parsedTriangles, stats: {
    vertexCount: vertices.length, triangleCount: triangles.length,
    samplingStridePixels: Number(meta.sampling_stride_pixels), source: meta.source,
    resolution: meta.nominal_source_resolution,
  } }
}

/** Only draw each shared triangle edge once; no re-triangulation is performed. */
export function tinEdgeIndices(triangles: [number, number, number][]): Uint32Array {
  const edges = new Set<string>()
  const result: number[] = []
  for (const triangle of triangles) {
    for (const [a, b] of [[triangle[0], triangle[1]], [triangle[1], triangle[2]], [triangle[2], triangle[0]]]) {
      const low = Math.min(a, b), high = Math.max(a, b), key = `${low}:${high}`
      if (!edges.has(key)) { edges.add(key); result.push(low, high) }
    }
  }
  return Uint32Array.from(result)
}

function createPrimitive(data: TinData, displayOffsetM: number): Primitive {
  const positions = new Float64Array(data.vertices.length * 3)
  data.vertices.forEach(([lon, lat, height], i) => {
    const point = Cartesian3.fromDegrees(lon, lat, height + displayOffsetM)
    positions.set([point.x, point.y, point.z], i * 3)
  })
  const attributes = new GeometryAttributes()
  attributes.position = new GeometryAttribute({ componentDatatype: ComponentDatatype.DOUBLE, componentsPerAttribute: 3, values: positions })
  const geometry = new Geometry({
    attributes,
    indices: tinEdgeIndices(data.triangles), primitiveType: PrimitiveType.LINES,
    boundingSphere: BoundingSphere.fromVertices(Array.from(positions)),
  })
  return new Primitive({
    geometryInstances: new GeometryInstance({ geometry, attributes: { color: ColorGeometryInstanceAttribute.fromColor(Color.fromCssColorString('#f8e695')) } }),
    appearance: new PerInstanceColorAppearance({ flat: true, translucent: false }), asynchronous: false,
  })
}

/** A layer owns at most one primitive; removal and viewer teardown release its resources. */
export function createTinLayer(viewer: Viewer, data: TinData, displayOffsetM = 2) {
  if (!Number.isFinite(displayOffsetM)) throw new Error('TIN 显示偏移无效')
  let primitive: Primitive | undefined
  let disposed = false
  function hide() {
    if (!primitive) return
    const previous = primitive
    primitive = undefined
    if (!viewer.isDestroyed()) {
      const removed = viewer.scene.primitives.remove(previous)
      // PrimitiveCollection destroys on removal by default; honor non-default ownership as well.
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
      const next = createPrimitive(data, displayOffsetM)
      try { viewer.scene.primitives.add(next); primitive = next; viewer.scene.requestRender() }
      catch (error) { if (!next.isDestroyed()) next.destroy(); throw error }
    },
    dispose() { if (!disposed) { disposed = true; hide() } },
  }
}
