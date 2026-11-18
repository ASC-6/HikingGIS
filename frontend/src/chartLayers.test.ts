import { expect, it, vi } from 'vitest'
import { createChartLayers } from './chartLayers'

it('defaults to both; supports all three states and refuses disabling the last layer without network calls', () => {
  const fetch = vi.fn(() => { throw new Error('Display toggles must not request data') })
  vi.stubGlobal('fetch', fetch)
  try {
    const state = createChartLayers()
    expect([state.elevation.value, state.slope.value, state.kind.value]).toEqual([true, true, 'combined'])
    state.toggle('elevation'); expect(state.kind.value).toBe('slope')
    state.toggle('slope'); expect(state.kind.value).toBe('slope')
    state.toggle('elevation'); state.toggle('slope'); expect(state.kind.value).toBe('elevation')
    state.toggle('elevation'); expect(state.kind.value).toBe('elevation')
    state.reset(); expect(state.kind.value).toBe('combined')
    expect(fetch).not.toHaveBeenCalled()
  } finally { vi.unstubAllGlobals() }
})
