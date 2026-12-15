import { afterEach, describe, expect, it, vi } from 'vitest'
import { ESRI_MAP_SERVICE, ESRI_MAX_LEVEL, esriTileTemplate, goldenSummitRectangle, goldenSummitTilePath, GOLDEN_SUMMIT, verifyGoldenSummitTile } from './esriOnlineBase'

afterEach(() => vi.unstubAllGlobals())
describe('Esri public preview', () => {
  it('uses only the official authenticated endpoint, validated ceiling, and fixed public area', () => {
    expect(ESRI_MAX_LEVEL).toBe(17)
    expect(esriTileTemplate('fixture&x=1')).toBe(ESRI_MAP_SERVICE + '/tile/{z}/{y}/{x}?blankTile=false&token=fixture%26x%3D1')
    expect(goldenSummitTilePath('fixture')).toMatch(/\/tile\/17\/\d+\/\d+\?blankTile=false&token=fixture$/)
    expect(() => esriTileTemplate(' ')).toThrow()
    const [w,s,e,n] = goldenSummitRectangle
    expect(GOLDEN_SUMMIT.lon).toBeGreaterThan(w)
    expect(GOLDEN_SUMMIT.lon).toBeLessThan(e)
    expect(GOLDEN_SUMMIT.lat).toBeGreaterThan(s)
    expect(GOLDEN_SUMMIT.lat).toBeLessThan(n)
  })

  it.each([new Response('', {status: 404}), new Response('{}', {headers: {'Content-Type': 'application/json'}}),
    new Response('placeholder', {headers: {'Content-Type': 'image/jpeg', 'blank-tile': 'true'}})])('rejects missing or non-image responses', async response => {
    const fetchMock = vi.fn(async () => response)
    vi.stubGlobal('fetch', fetchMock)
    await expect(verifyGoldenSummitTile('fixture',new AbortController().signal)).rejects.toThrow('imagery not available')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('requires decoded standard tiles and passes through abort signal without redirect', async () => {
    const fetchMock = vi.fn(async () => new Response('fixture', {headers: {'Content-Type': 'image/jpeg'}}))
    vi.stubGlobal('fetch', fetchMock)
    const close = vi.fn()
    const bitmap = vi.fn(async () => ({width:256,height:256,close}))
    vi.stubGlobal('createImageBitmap', bitmap)
    const controller = new AbortController()
    await expect(verifyGoldenSummitTile('fixture',controller.signal)).resolves.toBeUndefined()
    expect(fetchMock).toHaveBeenCalledWith(goldenSummitTilePath('fixture'), expect.objectContaining({signal:controller.signal,redirect:'error',credentials:'omit'}))
    expect(close).toHaveBeenCalledOnce()
    bitmap.mockResolvedValueOnce({width:128,height:256,close})
    await expect(verifyGoldenSummitTile('fixture',controller.signal)).rejects.toThrow('unexpected tile')
    expect(close).toHaveBeenCalledTimes(2)
  })
})
