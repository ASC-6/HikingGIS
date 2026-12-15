// Never pass the request URL, provider body or browser error to UI, analytics or logs.
export const tileMessages = {
  permission: '服务拒绝访问，请核对浏览器端 Key、影像权限和域名白名单。',
  rate: '服务提示限流，请稍后重试。',
  network: '连接失败或浏览器跨域限制，请检查网络及来源设置。',
  redirect: '服务发生重定向，已停止跟随。',
  timeout: '等待影像超时，请检查连接。',
  missing: '服务未提供该瓦片。',
  http: '影像服务暂不可用。',
  'non-image': '服务返回了非影像内容。',
  bytes: '影像超过单片大小限制。',
  size: '影像尺寸不符，须为 256 × 256。',
  decode: '影像解码失败。',
} as const
export type TileReason = keyof typeof tileMessages
export class TileFailure extends Error {
  constructor(readonly reason: TileReason) { super(reason) }
}

const limit = 700_000
function starts(data: Uint8Array, prefix: number[], at = 0) {
  return prefix.every((v, i) => data[at + i] === v)
}
export function inspectTile(data: Uint8Array, header: string | null) {
  const supplied = (header ?? '').toLowerCase().split(';')[0].trim().replace(/^image\/jpg$/, 'image/jpeg')
  const sig = starts(data, [137,80,78,71,13,10,26,10]) ? 'image/png'
    : starts(data, [255,216,255]) ? 'image/jpeg'
    : starts(data, [82,73,70,70]) && starts(data, [87,69,66,80], 8) ? 'image/webp' : ''
  if (!sig) {
    const prefix = new TextDecoder().decode(data.subarray(0, 2048))
    if (/限流|配额|超出次[数限]|too many requests|quota|rate limit|\b429\b/i.test(prefix)) throw new TileFailure('rate')
    if (/白名单|权限|无权|未授权|访问被拒绝|鉴权|密钥|[Kk]ey无效|forbidden|unauth|denied|invalid (tk|key|token)|\b40[13]\b/i.test(prefix)) throw new TileFailure('permission')
    throw new TileFailure('non-image')
  }
  if (supplied !== sig && !['', 'application/octet-stream', 'binary/octet-stream', 'application/binary'].includes(supplied)) {
    throw new TileFailure('non-image')
  }
  // Avoid decoding huge rasters disguised as small, highly compressed tiles.
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength)
  const dimensions = (width: number, height: number) => {
    if (width !== 256 || height !== 256) throw new TileFailure('size')
  }
  if (sig === 'image/png' && data.length >= 24) dimensions(view.getUint32(16), view.getUint32(20))
  if (sig === 'image/webp' && data.length >= 30) {
    const tag = view.getUint32(12)
    if (tag === 0x56503858) {
      if (data[20] & 2) throw new TileFailure('decode') // animated
      dimensions(1 + (view.getUint32(24, true) & 0xffffff), 1 + (view.getUint32(26, true) >>> 8))
    } else if (tag === 0x56503820) dimensions(view.getUint16(26, true) & 16383, view.getUint16(28, true) & 16383)
    else if (tag === 0x5650384c) {
      const bits = view.getUint32(21, true)
      dimensions((bits & 16383) + 1, ((bits >>> 14) & 16383) + 1)
    }
  }
  if (sig === 'image/jpeg') {
    for (let i = 2; i + 9 < data.length && data[i] === 255;) {
      if (data[i + 1] === 255) { i++; continue }
      const marker = data[i + 1], length = view.getUint16(i + 2)
      if (marker >= 192 && marker <= 207 && ![196, 200, 204].includes(marker)) {
        dimensions(view.getUint16(i + 7), view.getUint16(i + 5))
        break
      }
      if (length < 2 || marker === 218) break
      i += length + 2
    }
  }
  return sig
}

async function validate(blob: Blob) {
  try {
    if (typeof createImageBitmap === 'function') {
      const image = await createImageBitmap(blob)
      try { return image.width === 256 && image.height === 256 } finally { image.close() }
    }
    const element = new Image()
    const src = URL.createObjectURL(blob)
    try {
      element.src = src
      await element.decode()
      return element.naturalWidth === 256 && element.naturalHeight === 256
    } finally { URL.revokeObjectURL(src) }
  } catch { throw new TileFailure('decode') }
}

export async function checkedTile(url: string, signal: AbortSignal) {
  const response = await fetch(url, { signal, credentials: 'omit', cache: 'no-store',
    redirect: 'manual', referrerPolicy: 'strict-origin' })
  const code = response.status
  const failure = response.type === 'opaqueredirect' || (code >= 300 && code < 400) ? 'redirect'
    : [401, 403].includes(code) ? 'permission' : code === 429 ? 'rate' : code === 404 ? 'missing'
    : !response.ok ? 'http' : Number(response.headers.get('content-length')) > limit ? 'bytes' : null
  if (failure || !response.body) {
    void response.body?.cancel().catch(() => {})
    throw new TileFailure(failure ?? 'non-image')
  }
  const reader = response.body.getReader()
  const chunks: Uint8Array[] = []
  let length = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      length += value.byteLength
      if (length > limit) {
        void reader.cancel().catch(() => {})
        throw new TileFailure('bytes')
      }
      chunks.push(value)
    }
  } finally { reader.releaseLock() }
  const bytes = new Uint8Array(length)
  let offset = 0
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength }
  const blob = new Blob([bytes], { type: inspectTile(bytes, response.headers.get('content-type')) })
  if (!(await validate(blob))) throw new TileFailure('size')
  signal.throwIfAborted()
  return blob
}
