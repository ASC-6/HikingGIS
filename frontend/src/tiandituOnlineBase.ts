// Same public endpoint and Mercator grid as the one-time Golden Summit probe.
const TDT_WMTS = 'https://t0.tianditu.gov.cn/img_w/wmts'
export const TDT_MAX_LEVEL = 18
export const GOLDEN_SUMMIT = { lon: 114.173305, lat: 27.4552029 } as const
export const goldenSummitRectangle = [114.146, 27.432, 114.201, 27.480] as const
export const TDT_ATTRIBUTION = '<a href="https://www.tianditu.gov.cn/" target="_blank" rel="noopener noreferrer">影像：国家地理信息公共服务平台（天地图）</a>'
const MAX_PREFLIGHT_BYTES = 700_000

export function tiandituTileTemplate(key: string): string {
  if (!key.trim()) throw new Error('missing authorization')
  return TDT_WMTS + '?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=img&STYLE=default' +
    '&TILEMATRIXSET=w&FORMAT=tiles&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&tk=' + encodeURIComponent(key.trim())
}

export function tiandituSummitTileUrl(key: string): string {
  const n = 2 ** TDT_MAX_LEVEL
  const lat = GOLDEN_SUMMIT.lat * Math.PI / 180
  const x = Math.floor((GOLDEN_SUMMIT.lon + 180) / 360 * n)
  const y = Math.floor((1 - Math.asinh(Math.tan(lat)) / Math.PI) / 2 * n)
  return tiandituTileTemplate(key).replace('{z}', String(TDT_MAX_LEVEL)).replace('{y}', String(y)).replace('{x}', String(x))
}

export async function verifyTiandituSummitTile(key: string, signal: AbortSignal): Promise<void> {
  const response = await fetch(tiandituSummitTileUrl(key), {
    signal, credentials: 'omit', redirect: 'error', cache: 'no-store', referrerPolicy: 'strict-origin',
  })
  if (!response.ok || !response.body || Number(response.headers.get('content-length')) > MAX_PREFLIGHT_BYTES) {
    await response.body?.cancel()
    throw new Error('imagery not available')
  }
  const reader = response.body.getReader()
  const parts: ArrayBuffer[] = []
  let size = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > MAX_PREFLIGHT_BYTES) {
        await reader.cancel()
        throw new Error('unexpected tile size')
      }
      parts.push(Uint8Array.from(value).buffer)
    }
  } finally { reader.releaseLock() }
  // Decode the response, not just its headers. A permission message may arrive as HTTP 200.
  const image = await createImageBitmap(new Blob(parts))
  try {
    if (image.width !== 256 || image.height !== 256 || signal.aborted) throw new Error('unexpected tile')
  } finally { image.close() }
}
