import {
  BoundingSphere, Cartesian2, Cartesian3, Cartesian4, Color, ComponentDatatype, Geometry, GeometryAttribute, GeometryAttributes,
  GeometryInstance, GeometryPipeline, Material, MaterialAppearance, Primitive, PrimitiveType, Resource,
  type Viewer,
} from 'cesium'
import type { DemSurface } from './demSurfaceLayer'
import type { ImageryBounds } from './localImageryLayer'

/** Map WGS84 pixel-edge bounds to Cesium texture coordinates. South is t=0.
 * Cesium's texture upload flips ordinary HTML images to WebGL's bottom origin.
 * Out-of-range coordinates stay out of range, so the shader keeps the DEM base color.
 */
export function geographicTextureCoordinates(lon: number, lat: number, bounds: ImageryBounds): [number, number] {
  if (![lon, lat, bounds.west, bounds.east, bounds.south, bounds.north].every(Number.isFinite) ||
      bounds.west < -180 || bounds.east > 180 || bounds.south < -90 || bounds.north > 90 ||
      bounds.east <= bounds.west || bounds.north <= bounds.south) throw new Error('影像地理范围无效')
  return [(lon - bounds.west) / (bounds.east - bounds.west), (lat - bounds.south) / (bounds.north - bounds.south)]
}

/** Same positions, triangle indices and height as the source DEM; no offset or invented cells. */
export function buildTexturedDemGeometry(data: DemSurface, bounds: ImageryBounds): Geometry {
  const positions = new Float64Array(data.vertices.length * 3)
  const st = new Float32Array(data.vertices.length * 2)
  let west = 180, east = -180, south = 90, north = -90
  data.vertices.forEach(([lon, lat, height], i) => {
    const point = Cartesian3.fromDegrees(lon, lat, height)
    positions.set([point.x, point.y, point.z], i * 3)
    st.set(geographicTextureCoordinates(lon, lat, bounds), i * 2)
    west = Math.min(west, lon); east = Math.max(east, lon)
    south = Math.min(south, lat); north = Math.max(north, lat)
  })
  if (west > bounds.east || east < bounds.west || south > bounds.north || north < bounds.south) {
    throw new Error('影像与当前 DEM 不相交；未替换已有图层')
  }
  const attributes = new GeometryAttributes()
  attributes.position = new GeometryAttribute({ componentDatatype: ComponentDatatype.DOUBLE, componentsPerAttribute: 3, values: positions })
  attributes.st = new GeometryAttribute({ componentDatatype: ComponentDatatype.FLOAT, componentsPerAttribute: 2, values: st })
  const indices = new Uint32Array(data.triangles.length * 3)
  data.triangles.forEach((triangle, i) => indices.set(triangle, i * 3))
  return GeometryPipeline.computeNormal(new Geometry({ attributes, indices, primitiveType: PrimitiveType.TRIANGLES,
    boundingSphere: BoundingSphere.fromVertices(Array.from(positions)) }))
}

const shader = `
czm_material czm_getMaterial(czm_materialInput materialInput) {
  czm_material result = czm_getDefaultMaterial(materialInput);
  // Shade the terrain alone. Discrete colors must match their legend; the
  // daytime light and camera angle must not recolor classes or analysis.
  vec3 light = normalize(vec3(-0.45, 0.55, 0.78));
  vec3 base = terrainColor.rgb * (0.48 + 0.63 * max(0.0, dot(materialInput.normalEC, light)));
  vec2 mapUv = materialInput.st * mapTransform.xy + mapTransform.zw;
  if (mapEnabled > 0.0 && all(greaterThanEqual(mapUv, vec2(0.0))) && all(lessThanEqual(mapUv, vec2(1.0)))) {
    vec4 pixelColor = texture(mapImage, mapUv);
    base = mix(base, pixelColor.rgb, pixelColor.a);
  }
  vec2 imageryUv = materialInput.st * imageryTransform.xy + imageryTransform.zw;
  if (imageryEnabled > 0.0 && all(greaterThanEqual(imageryUv, vec2(0.0))) && all(lessThanEqual(imageryUv, vec2(1.0)))) {
    vec2 rgbPixel = (min(floor(imageryUv * imageSizePx), imageSizePx - 1.0) + 0.5) / imageSizePx;
    vec4 imagery = texture(image, rgbPixel);
    base = mix(base, imagery.rgb, imagery.a * opacity * imageryEnabled);
  }
  vec2 coverUv = materialInput.st * coverTransform.xy + coverTransform.zw;
  if (coverOpacity > 0.0 && all(greaterThanEqual(coverUv, vec2(0.0))) && all(lessThanEqual(coverUv, vec2(1.0)))) {
    vec2 cell = (min(floor(coverUv * coverSize), coverSize - 1.0) + 0.5) / coverSize;
    vec4 code = texture(coverImage, cell);
    base = mix(base, code.rgb, code.a * coverOpacity);
  }
  vec2 factorUv = materialInput.st * factorTransform.xy + factorTransform.zw;
  if (factorOpacity > 0.0 && all(greaterThanEqual(factorUv, vec2(0.0))) && all(lessThanEqual(factorUv, vec2(1.0)))) {
    vec2 cell = (min(floor(factorUv * factorSize), factorSize - 1.0) + 0.5) / factorSize;
    vec4 field = texture(factorImage, cell);
    base = mix(base, field.rgb, field.a * factorOpacity);
  }
  vec2 analysisUv = materialInput.st * analysisTransform.xy + analysisTransform.zw;
  if (analysisOpacity > 0.0 && all(greaterThanEqual(analysisUv, vec2(0.0))) && all(lessThanEqual(analysisUv, vec2(1.0)))) {
    vec2 pixel = (min(floor(analysisUv * analysisSize), analysisSize - 1.0) + 0.5) / analysisSize;
    vec4 analysis = texture(analysisImage, pixel);
    base = mix(base, analysis.rgb, analysis.a * analysisOpacity);
  }
  vec2 edgePx = min(materialInput.st, 1.0 - materialInput.st) / max(fwidth(materialInput.st), vec2(0.000001));
  float rim = min(edgePx.x, edgePx.y);
  if (rim < 2.25) base = rim < 1.2 ? vec3(0.97, 1.0, 0.91) : vec3(0.06, 0.24, 0.21);
  result.diffuse = base;
  result.alpha = 1.0;
  return result;
}`

export function geographicTextureTransform(mesh: ImageryBounds, texture: ImageryBounds) {
  const [west, south] = geographicTextureCoordinates(mesh.west, mesh.south, texture)
  const [east, north] = geographicTextureCoordinates(mesh.east, mesh.north, texture)
  return new Cartesian4(east - west, north - south, west, south)
}

/** A textured replacement for the DEM Primitive, not an image on the ellipsoid.
 * Caller owns/hides its old DEM only after replace succeeds. Image failures and
 * late completions never remove a previously installed textured primitive.
 */
export function createTexturedDemSurfaceLayer(viewer: Viewer, data: DemSurface) {
  let primitive: Primitive | undefined
  let material: Material | undefined
  let meshBounds: ImageryBounds | undefined
  let hasImage = false
  let disposed = false, visible = true, imageryVisible = true, opacity = .75, generation = 0
  // Cesium queues a canvas uniform on one render and uploads it on the next.
  // In request-render mode the camera may remain stationary indefinitely.
  let afterFrame: (()=>void) | undefined
  type Channel = 'mapEnabled' | 'imageryEnabled' | 'coverOpacity' | 'factorOpacity' | 'analysisOpacity'
  const pending = new Set<Channel>()
  const alpha: Record<Channel, number> = { mapEnabled: 0, imageryEnabled: 0, coverOpacity: 0, factorOpacity: 0, analysisOpacity: 0 }
  function apply(name: Channel, value: number) {
    if (!Number.isFinite(value) || value < 0 || value > 1) throw new Error('图层强度必须为 0 至 1')
    alpha[name] = value
    if (!material || disposed || viewer.isDestroyed()) return
    material.uniforms[name] = pending.has(name) ? 0 : value
    viewer.scene.requestRender()
  }
  function scheduleUpload(channel?: Channel) {
    if (!viewer.scene.postRender || !material) return
    afterFrame?.()
    if (channel) {
      pending.add(channel)
      material.uniforms[channel] = 0
    }
    afterFrame = viewer.scene.postRender.addEventListener(() => {
      afterFrame?.()
      afterFrame = undefined
      if (disposed || viewer.isDestroyed() || !material || !visible) return
      for (const name of pending) material.uniforms[name] = alpha[name]
      pending.clear()
      viewer.scene.requestRender()
    })
  }
  function remove(item: Primitive, ownedMaterial?: Material) {
    try {
      if (!viewer.isDestroyed()) {
        const removed = viewer.scene.primitives.remove(item)
        if ((!removed || !viewer.scene.primitives.destroyPrimitives) && !item.isDestroyed()) item.destroy()
        viewer.scene.requestRender()
      } else if (!item.isDestroyed()) item.destroy()
    } finally {
      // A Primitive does not destroy the texture owned by its appearance's Material.
      if (ownedMaterial && !ownedMaterial.isDestroyed()) ownedMaterial.destroy()
    }
  }
  function ensureMaterial() {
    if (material) return material
    // Fix st to the mesh itself. Loading a small online tile first must not
    // change interpolation precision or the perimeter of the DEM.
    const bounds = { west: 180, south: 90, east: -180, north: -90 }
    for (const [x, y] of data.vertices) {
      bounds.west = Math.min(bounds.west, x); bounds.east = Math.max(bounds.east, x)
      bounds.south = Math.min(bounds.south, y); bounds.north = Math.max(bounds.north, y)
    }
    const geometry = buildTexturedDemGeometry(data, bounds)
    const identity = new Cartesian4(1, 1, 0, 0)
    const nextMaterial = new Material({ fabric: { type: 'HikingGISDemImageryRC11', uniforms: {
      mapImage: Material.DefaultImageId, mapTransform: identity, mapEnabled: 0,
      image: Material.DefaultImageId, opacity, imageryEnabled: 0, imageryTransform: identity,
      imageSizePx: new Cartesian2(1, 1),
      coverImage: Material.DefaultImageId, coverOpacity: 0, coverTransform: identity, coverSize: new Cartesian2(1, 1),
      factorImage: Material.DefaultImageId, factorOpacity: 0, factorTransform: identity, factorSize: new Cartesian2(1, 1),
      analysisImage: Material.DefaultImageId, analysisOpacity: 0, analysisTransform: identity,
      analysisSize: new Cartesian2(1, 1), terrainColor: Color.fromCssColorString('#8aa777'),
    }, source: shader }, translucent: false })
    const next = new Primitive({ geometryInstances: new GeometryInstance({ geometry }),
      appearance: new MaterialAppearance({ material: nextMaterial, flat: true, materialSupport: MaterialAppearance.MaterialSupport.TEXTURED,
        translucent: false, closed: false }), asynchronous: false, compressVertices: false, show: visible })
    try {
      viewer.scene.primitives.add(next)
    } catch (error) {
      if (!next.isDestroyed()) next.destroy()
      nextMaterial.destroy()
      throw error
    }
    meshBounds = bounds
    primitive = next
    material = nextMaterial
    return nextMaterial
  }
  function setGrid(name: 'analysis' | 'cover' | 'factor', canvas: HTMLCanvasElement | null, bounds: ImageryBounds) {
    if (disposed || viewer.isDestroyed() || (!canvas && !material)) return
    const uniforms = ensureMaterial().uniforms
    const channel = `${name}Opacity` as const
    if (canvas) {
      uniforms[name + 'Transform'] = geographicTextureTransform(meshBounds!, bounds)
      uniforms[name + 'Size'] = new Cartesian2(canvas.width, canvas.height)
      uniforms[name + 'Image'] = canvas
      scheduleUpload(channel)
    } else {
      pending.delete(channel)
      apply(channel, 0)
      uniforms[name + 'Image'] = Material.DefaultImageId
    }
    viewer.scene.requestRender()
  }
  return {
    prepare() { ensureMaterial(); viewer.scene.requestRender() },
    get installed() { return !!primitive },
    async replace(url: string, bounds: ImageryBounds, grid?: { width: number; height: number }): Promise<boolean> {
      const parsed = new URL(url)
      if (!['http:', 'https:'].includes(parsed.protocol) || !['localhost', '127.0.0.1', '[::1]'].includes(parsed.hostname)) {
        throw new Error('仅允许加载本机已核验的影像')
      }
      geographicTextureCoordinates(bounds.west, bounds.south, bounds)
      const version = ++generation
      const image = await Resource.fetchImage({ url, preferImageBitmap: false })
      if (!image) throw new Error('本地影像读取失败')
      if (disposed || viewer.isDestroyed() || version !== generation) return false
      const uniforms = ensureMaterial().uniforms
      uniforms.imageryTransform = geographicTextureTransform(meshBounds!, bounds)
      const size = image as { width?: number; height?: number }
      if (grid && (grid.width !== size.width || grid.height !== size.height)) throw new Error('真彩像元数与模板不一致')
      uniforms.imageSizePx = new Cartesian2(size.width ?? 1, size.height ?? 1)
      uniforms.image = image
      hasImage = true
      scheduleUpload('imageryEnabled')
      apply('imageryEnabled', imageryVisible ? 1 : 0)
      viewer.scene.requestRender()
      return true
    },
    setBasemap(canvas: HTMLCanvasElement | null, bounds: ImageryBounds) {
      if (disposed || viewer.isDestroyed() || (!canvas && !material)) return
      const uniforms = ensureMaterial().uniforms
      uniforms.mapTransform = geographicTextureTransform(meshBounds!, bounds)
      uniforms.mapImage = canvas ?? Material.DefaultImageId
      if (canvas) scheduleUpload('mapEnabled')
      apply('mapEnabled', canvas ? 1 : 0)
      viewer.scene.requestRender()
    },
    setOverlay(canvas: HTMLCanvasElement, bounds: ImageryBounds) { setGrid('analysis', canvas, bounds) },
    setCover(canvas: HTMLCanvasElement, bounds: ImageryBounds) { setGrid('cover', canvas, bounds) },
    setFactor(canvas: HTMLCanvasElement, bounds: ImageryBounds) { setGrid('factor', canvas, bounds) },
    setOverlayOpacity(value: number) { apply('analysisOpacity', value) },
    setCoverOpacity(value: number) { apply('coverOpacity', value) },
    setFactorOpacity(value: number) { apply('factorOpacity', value) },
    clearOverlay() { if (meshBounds) setGrid('analysis', null, meshBounds) },
    clearFactor() { if (meshBounds) setGrid('factor', null, meshBounds) },
    clearImagery() {
      generation++
      hasImage = false
      if (material && !disposed && !viewer.isDestroyed()) {
        apply('imageryEnabled', 0)
        material.uniforms.image = Material.DefaultImageId
        viewer.scene.requestRender()
      }
    },
    setVisible(value: boolean) {
      visible = value
      if (visible && pending.size && !disposed && !viewer.isDestroyed()) scheduleUpload()
      if (primitive && !disposed && !viewer.isDestroyed()) { primitive.show = value; viewer.scene.requestRender() }
    },
    setImageryVisible(value: boolean) {
      imageryVisible = value
      apply('imageryEnabled', value && hasImage ? 1 : 0)
    },
    setOpacity(value: number) {
      if (!Number.isFinite(value) || value < 0 || value > 1) throw new Error('透明度必须为 0 至 1')
      opacity = value
      if (material && !disposed && !viewer.isDestroyed()) { material.uniforms.opacity = value; viewer.scene.requestRender() }
    },
    dispose() {
      if (disposed) return
      afterFrame?.(); afterFrame = undefined
      disposed = true; generation++
      if (primitive) remove(primitive, material)
      primitive = undefined; material = undefined
    },
  }
}
