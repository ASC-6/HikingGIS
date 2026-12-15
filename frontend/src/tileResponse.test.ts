import { afterEach, describe, expect, it, vi } from 'vitest'
import { checkedTile, inspectTile, TileFailure } from './tileResponse'
import { createViewTiles, type LoadedTile, type TileStatus } from './viewTiles'

function png(width = 256) {
  const bytes = new Uint8Array(24)
  bytes.set([137,80,78,71,13,10,26,10])
  const view = new DataView(bytes.buffer)
  view.setUint32(16, width)
  view.setUint32(20, 256)
  return bytes
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })

describe('天地图响应与诊断边界', () => {
  it('仅在真实签名匹配时接受未知媒体类型，仍要求尺寸和解码', async () => {
    expect(inspectTile(png(), 'application/octet-stream')).toBe('image/png')
    expect(inspectTile(new Uint8Array([255,216,255]), 'image/jpg')).toBe('image/jpeg')
    expect(inspectTile(new TextEncoder().encode('RIFF0000WEBP'), null)).toBe('image/webp')
    expect(() => inspectTile(png(), 'image/jpeg')).toThrow('non-image')
    expect(() => inspectTile(png(8192), 'image/png')).toThrow('size')
    const bitmap = vi.fn().mockRejectedValue(new Error('private data'))
    vi.stubGlobal('fetch', vi.fn(async () => new Response(png())))
    vi.stubGlobal('createImageBitmap', bitmap)
    await expect(checkedTile('fixture', new AbortController().signal)).rejects.toThrow(/^decode$/)
    expect(bitmap).toHaveBeenCalledOnce()
  })

  it.each([['{"message":"无权限"}', 'permission'], ['too many requests', 'rate'],
    ['限流', 'rate'], ['<html>service error</html>', 'non-image']])('分类错误时不泄漏正文 %s', (prefix, reason) => {
    expect(() => inspectTile(new TextEncoder().encode(prefix + ' private data'), 'image/png'))
      .toThrow(new TileFailure(reason as TileFailure['reason']))
  })

  it('控制流式读取的总字节数，拒绝无声明的大响应', async () => {
    const decode = vi.fn()
    vi.stubGlobal('createImageBitmap', decode)
    vi.stubGlobal('fetch', vi.fn(async () => new Response(new ReadableStream({
      start(stream) { stream.enqueue(png()); stream.enqueue(new Uint8Array(700000)); stream.close() },
    }))))
    await expect(checkedTile('fixture', new AbortController().signal)).rejects.toThrow('bytes')
    expect(decode).not.toHaveBeenCalled()
  })

  it('以来源域作为请求来源且不跟随跳转、不发送凭据', async () => {
    const call = vi.fn(async () => new Response(null, { status: 302 }))
    vi.stubGlobal('fetch', call)
    await expect(checkedTile('fixture', new AbortController().signal)).rejects.toThrow('redirect')
    expect(call).toHaveBeenCalledWith('fixture', expect.objectContaining({
      credentials: 'omit', cache: 'no-store', redirect: 'manual', referrerPolicy: 'strict-origin',
    }))
  })
})

const tile = { x: 2, y: 2, column: 2, row: 2, z: 5, size: 1 }
const sample = () => new Response(png())
describe('视区瓦片调度', () => {
  it.each([[403, 'permission'], [429, 'rate']] as const)('遇到 %i 暂停并发和父片重试', async (status, reason) => {
    const fetchMock = vi.fn(async () => new Response(null, { status }))
    vi.stubGlobal('fetch', fetchMock)
    let settled: TileStatus | undefined
    const layer = createViewTiles('mock', (_, __, info) => { if (info.settled) settled = info })
    const targets = Array.from({ length: 18 }, (_, column) => ({ ...tile, column, x: column }))
    try {
      layer.update(targets)
      await vi.waitFor(() => expect(settled).toMatchObject({ reason, total: 18, ready: 0 }))
      layer.update(targets)
      expect(fetchMock).toHaveBeenCalledTimes(5)
    } finally { layer.dispose() }
  })
  it('缺片时只请求一个共同父片，恢复后释放旧图，离场释放其余图', async () => {
    const call = vi.fn(async () => sample())
      .mockResolvedValueOnce(new Response(null, { status: 404 }))
      .mockResolvedValueOnce(new Response(null, { status: 404 }))
    vi.stubGlobal('fetch', call)
    vi.stubGlobal('createImageBitmap', async () => ({ width: 256, height: 256, close() {} }))
    const remove = vi.spyOn(URL, 'revokeObjectURL')
    const frames: LoadedTile[][] = []
    const layer = createViewTiles('mock', (loaded, _, info) => { if (info.settled) frames.push(loaded) })
    const targets = [tile, { ...tile, x: 3, column: 3 }]
    try {
      layer.update(targets)
      await vi.waitFor(() => expect(frames.at(-1)?.map(v => v.z)).toEqual([4]))
      expect(call).toHaveBeenCalledTimes(3)
      layer.update(targets)
      await vi.waitFor(() => expect(frames.at(-1)?.map(v => v.z)).toEqual([5, 5]))
      expect(remove).toHaveBeenCalledTimes(1)
    } finally { layer.dispose() }
    expect(remove).toHaveBeenCalledTimes(3)
  })
  it('快速平移、切页取消在途请求，过时响应不能覆盖新视区', async () => {
    const signals: AbortSignal[] = []
    const fetchMock = vi.fn((_: string, init: RequestInit) => new Promise<Response>((_, reject) => {
      const signal = init.signal!
      signals.push(signal)
      signal.addEventListener('abort', () => reject(new Error('cancelled')))
    }))
    vi.stubGlobal('fetch', fetchMock)
    const publish = vi.fn()
    const layer = createViewTiles('mock', publish)
    layer.update([tile])
    layer.update([{ ...tile, column: 3 }])
    expect(signals.map(s => s.aborted)).toEqual([true, false])
    layer.dispose()
    await Promise.resolve()
    expect(signals.every(s => s.aborted)).toBe(true)
    expect(publish).toHaveBeenCalledTimes(2)
  })
})
