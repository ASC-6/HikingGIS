import { describe, expect, it, vi } from 'vitest'
import { createPersistentViewer } from './persistentViewer'

describe('可复用 Viewer 所有者生命周期工具', () => {
  it('并发初始化及再次进入首页都复用同一实例', async () => {
    const viewer = { destroy: vi.fn() }
    const create = vi.fn(async () => viewer)
    const owner = createPersistentViewer<typeof viewer>()
    const [first, second] = await Promise.all([owner.ensure(create), owner.ensure(create)])
    expect(first).toBe(second)
    expect(await owner.ensure(create)).toBe(first)
    expect(create).toHaveBeenCalledTimes(1)
    expect(viewer.destroy).not.toHaveBeenCalled()
    owner.dispose()
    owner.dispose()
    expect(viewer.destroy).toHaveBeenCalledTimes(1)
  })
  it('初始化过程中卸载，迟到实例会销毁而非残留', async () => {
    const viewer = { destroy: vi.fn() }
    let finish!: (value: typeof viewer) => void
    const owner = createPersistentViewer<typeof viewer>()
    const pending = owner.ensure(() => new Promise(resolve => { finish = resolve }))
    owner.dispose()
    finish(viewer)
    expect(await pending).toBeUndefined()
    expect(owner.get()).toBeUndefined()
    expect(viewer.destroy).toHaveBeenCalledTimes(1)
  })
  it('初始化失败不会占住实例，可重新初始化', async () => {
    const owner = createPersistentViewer<{ destroy(): void }>()
    await expect(owner.ensure(async () => { throw new Error('WebGL unavailable') })).rejects.toThrow('WebGL')
    const viewer = { destroy: vi.fn() }
    expect(await owner.ensure(async () => viewer)).toBe(viewer)
    owner.dispose()
  })
})
