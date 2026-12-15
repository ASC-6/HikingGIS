import { afterEach, describe, expect, it, vi } from 'vitest'
import { TDT_MAX_LEVEL, tiandituTileTemplate, tiandituSummitTileUrl, verifyTiandituSummitTile } from './tiandituOnlineBase'

afterEach(() => vi.unstubAllGlobals())

describe('Tianditu online preview', () => {
  it('uses the fixed public tile, correct row/column, and only the tested endpoint', () => {
    const url = new URL(tiandituSummitTileUrl(' fixture&key '))
    expect(url.origin + url.pathname).toBe('https://t0.tianditu.gov.cn/img_w/wmts')
    const params: Record<string, string> = {}; url.searchParams.forEach((value, name) => { params[name] = value })
    expect(params).toMatchObject({
      REQUEST: 'GetTile', LAYER: 'img', TILEMATRIXSET: 'w', FORMAT: 'tiles',
      TILEMATRIX: String(TDT_MAX_LEVEL), TILEROW: '110267', TILECOL: '214210', tk: 'fixture&key',
    })
    expect(() => tiandituTileTemplate(' ')).toThrow()
  })

  it('decodes a tile using the loopback referrer policy and releases it', async () => {
    const close = vi.fn()
    const fetcher = vi.fn(async () => new Response(new Uint8Array([1, 2, 3])))
    vi.stubGlobal('fetch', fetcher)
    vi.stubGlobal('createImageBitmap', vi.fn(async () => ({ width: 256, height: 256, close })))
    await verifyTiandituSummitTile('fixture', new AbortController().signal)
    expect(fetcher).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({
      referrerPolicy: 'strict-origin', credentials: 'omit', cache: 'no-store', redirect: 'error',
    }))
    expect(close).toHaveBeenCalledOnce()
  })

  it('fails on an HTTP 200 permission response that is not a tile', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('invalid key')))
    vi.stubGlobal('createImageBitmap', vi.fn(async () => { throw new Error('cannot decode') }))
    await expect(verifyTiandituSummitTile('fixture', new AbortController().signal)).rejects.toThrow()
  })

  it('rejects an oversized streamed response before decoding', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(new Uint8Array(700001))))
    const decode = vi.fn()
    vi.stubGlobal('createImageBitmap', decode)
    await expect(verifyTiandituSummitTile('fixture', new AbortController().signal)).rejects.toThrow('unexpected tile size')
    expect(decode).not.toHaveBeenCalled()
  })
})
