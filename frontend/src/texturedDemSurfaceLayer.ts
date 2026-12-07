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
  vec3 base = terrainColor.rgb;
  vec2 imageryUv = materialInput.st * imageryTransform.xy + imageryTransform.zw;
  if (imageryEnabled > 0.0 && all(greaterThanEqual(imageryUv, vec2(0.0))) && all(lessThanEqual(imageryUv, vec2(1.0)))) {
    vec4 imagery = texture(image, imageryUv);
    base = mix(base, imagery.rgb, imagery.a * opacity * imageryEnabled);
  }
  vec2 analysisUv = materialInput.st * analysisTransform.xy + analysisTransform.zw;
  if (analysisOpacity > 0.0 && all(greaterThanEqual(analysisUv, vec2(0.0))) && all(lessThanEqual(analysisUv, vec2(1.0)))) {
    vec2 pixel = (min(floor(analysisUv * analysisSize), analysisSize - 1.0) + 0.5) / analysisSize;
    vec4 analysis = texture(analysisImage, pixel);
    base = mix(base, analysis.rgb, analysis.a * analysisOpacity);
  }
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
  function ensureMaterial(bounds: ImageryBounds) {
    if (material) return material
    const geometry = buildTexturedDemGeometry(data, bounds)
    const identity = new Cartesian4(1, 1, 0, 0)
    const nextMaterial = new Material({ fabric: { type: 'HikingGISDemImagery', uniforms: {
      image: Material.DefaultImageId, opacity, imageryEnabled: 0, imageryTransform: identity,
      analysisImage: Material.DefaultImageId, analysisOpacity: 0, analysisTransform: identity,
      analysisSize: new Cartesian2(1, 1), terrainColor: Color.fromCssColorString('#8aa777'),
    }, source: shader }, translucent: false })
    const next = new Primitive({ geometryInstances: new GeometryInstance({ geometry }),
      appearance: new MaterialAppearance({ material: nextMaterial, materialSupport: MaterialAppearance.MaterialSupport.TEXTURED,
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
  return {
    get installed() { return !!primitive },
    async replace(url: string, bounds: ImageryBounds): Promise<boolean> {
      const parsed = new URL(url)
      if (!['http:', 'https:'].includes(parsed.protocol) || !['localhost', '127.0.0.1', '[::1]'].includes(parsed.hostname)) {
        throw new Error('仅允许加载本机已核验的影像')
      }
      geographicTextureCoordinates(bounds.west, bounds.south, bounds)
      const version = ++generation
      const image = await Resource.fetchImage({ url, preferImageBitmap: false })
      if (!image) throw new Error('本地影像读取失败')
      if (disposed || viewer.isDestroyed() || version !== generation) return false
      const uniforms = ensureMaterial(bounds).uniforms
      uniforms.imageryTransform = geographicTextureTransform(meshBounds!, bounds)
      uniforms.image = image
      hasImage = true
      uniforms.imageryEnabled = imageryVisible ? 1 : 0
      viewer.scene.requestRender()
      return true
    },
    setOverlay(canvas: HTMLCanvasElement, bounds: ImageryBounds) {
      if (disposed || viewer.isDestroyed()) return
      const uniforms = ensureMaterial(bounds).uniforms
      uniforms.analysisTransform = geographicTextureTransform(meshBounds!, bounds)
      uniforms.analysisSize = new Cartesian2(canvas.width, canvas.height)
      uniforms.analysisImage = canvas
      viewer.scene.requestRender()
    },
    setOverlayOpacity(value: number) {
      if (material && !disposed && !viewer.isDestroyed()) {
        material.uniforms.analysisOpacity = value
        viewer.scene.requestRender()
      }
    },
    clearOverlay() {
      if (material && !disposed && !viewer.isDestroyed()) {
        material.uniforms.analysisOpacity = 0
        material.uniforms.analysisImage = Material.DefaultImageId
        viewer.scene.requestRender()
      }
    },
    clearImagery() {
      generation++
      hasImage = false
      if (material && !disposed && !viewer.isDestroyed()) {
        material.uniforms.imageryEnabled = 0
        material.uniforms.image = Material.DefaultImageId
        viewer.scene.requestRender()
      }
    },
    setVisible(value: boolean) {
      visible = value
      if (primitive && !disposed && !viewer.isDestroyed()) { primitive.show = value; viewer.scene.requestRender() }
    },
    setImageryVisible(value: boolean) {
      imageryVisible = value
      if (material && !disposed && !viewer.isDestroyed()) { material.uniforms.imageryEnabled = value && hasImage ? 1 : 0; viewer.scene.requestRender() }
    },
    setOpacity(value: number) {
      if (!Number.isFinite(value) || value < 0 || value > 1) throw new Error('透明度必须为 0 至 1')
      opacity = value
      if (material && !disposed && !viewer.isDestroyed()) { material.uniforms.opacity = value; viewer.scene.requestRender() }
    },
    dispose() {
      if (disposed) return
      disposed = true; generation++
      if (primitive) remove(primitive, material)
      primitive = undefined; material = undefined
    },
  }
}
