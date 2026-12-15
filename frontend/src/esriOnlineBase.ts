// Esri's authenticated application endpoint. The anonymous probe endpoint is not a deployment credential.
export const ESRI_MAP_SERVICE = 'https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer'
export const ESRI_MAX_LEVEL = 17
export const GOLDEN_SUMMIT = { lon: 114.173305, lat: 27.4552029 } as const // public landmark, independent of GPX
export const goldenSummitRectangle = [114.146, 27.432, 114.201, 27.480] as const
export const ESRI_ATTRIBUTION = '<a href="https://www.esri.com/en-us/legal/terms/web-site-service" target="_blank" rel="noopener noreferrer">Esri, Vantor, Earthstar Geographics, and the GIS User Community</a>'

export function esriTileTemplate(key: string): string {
  if (!key.trim()) throw new Error('missing authorization')
  return ESRI_MAP_SERVICE + '/tile/{z}/{y}/{x}?blankTile=false&token=' + encodeURIComponent(key.trim())
}

export function goldenSummitTilePath(key: string): string {
  const n = 2 ** ESRI_MAX_LEVEL
  const lat = GOLDEN_SUMMIT.lat * Math.PI / 180
  const x = Math.floor((GOLDEN_SUMMIT.lon + 180) / 360 * n)
  const y = Math.floor((1 - Math.asinh(Math.tan(lat)) / Math.PI) / 2 * n)
  return esriTileTemplate(key).replace('{z}', String(ESRI_MAX_LEVEL)).replace('{y}', String(y)).replace('{x}', String(x))
}

export async function verifyGoldenSummitTile(key: string, signal: AbortSignal): Promise<void> {
  const response = await fetch(goldenSummitTilePath(key), {
    signal, credentials: 'omit', redirect: 'error', cache: 'no-store', referrerPolicy: 'strict-origin',
  })
  if (!response.ok || /^(?:true|1)$/i.test(response.headers.get('blank-tile') ?? '') ||
      !/^image\/(?:jpeg|png)(?:;|$)/i.test(response.headers.get('content-type') ?? '')) {
    throw new Error('imagery not available')
  }
  const image = await createImageBitmap(await response.blob())
  try {
    if (image.width !== 256 || image.height !== 256 || signal.aborted) throw new Error('unexpected tile')
  } finally { image.close() }
}
