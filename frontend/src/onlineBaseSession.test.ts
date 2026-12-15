import { afterEach, describe, expect, it, vi } from 'vitest'
import { createOnlineBaseSession } from './onlineBaseSession'

afterEach(() => vi.useRealTimers())
describe('在线卫星底图的退出和回退', () => {
  it('创建时不初始化网络，退出只释放已装上的图层', async () => {
    const c=vi.fn(), remove=vi.fn(), install=vi.fn(() => remove)
    const load=vi.fn(async () => 'tile')
    const s=createOnlineBaseSession(c,install)
    expect(load).not.toHaveBeenCalled()
    await s.start(load)
    expect(install).toHaveBeenCalledTimes(1)
    expect(c.mock.calls.map(([p])=>p)).toEqual(['connecting','online'])
    s.offline(); s.offline()
    expect(remove).toHaveBeenCalledTimes(1)
  })
  it('取消后忽略迟到的 provider', async () => {
    let complete: ((p: string)=>void) | undefined
    const load=new Promise<string>(done=>{complete=done})
    const c=vi.fn(), install=vi.fn(() => vi.fn())
    const s=createOnlineBaseSession(c,install)
    const done=s.start(()=>load)
    s.offline(); complete?.('late'); await done
    expect(install).not.toHaveBeenCalled()
    expect(c.mock.calls.at(-1)?.[0]).toBe('offline')
  })
  it('瓦片错误立即回退且不重复释放', async () => {
    let onError=()=>{}
    const c=vi.fn(), remove=vi.fn()
    const s=createOnlineBaseSession(c,(_p: string, f)=>{onError=f;return remove})
    await s.start(async ()=>'tile')
    onError();onError()
    expect(remove).toHaveBeenCalledTimes(1)
    expect(c.mock.calls.at(-1)?.[0]).toBe('fallback')
  })
  it('超时保留本地，迟到结果不安装', async () => {
    vi.useFakeTimers()
    let complete: ((p: string)=>void) | undefined
    const c=vi.fn(), install=vi.fn(() => vi.fn())
    const s=createOnlineBaseSession(c,install,25)
    const done=s.start(()=>new Promise<string>(r=>{complete=r}))
    await vi.advanceTimersByTimeAsync(25)
    complete?.('late'); await done
    expect(install).not.toHaveBeenCalled()
    expect(c.mock.calls.at(-1)?.[0]).toBe('fallback')
  })
  it('provider 拒绝时不把原始错误或密钥展示给用户', async () => {
    const c=vi.fn(), install=vi.fn(() => vi.fn())
    const s=createOnlineBaseSession(c,install)
    await s.start(async ()=>{throw new Error('sensitive')})
    expect(JSON.stringify(c.mock.calls)).not.toContain('sensitive')
    expect(c.mock.calls.at(-1)?.[0]).toBe('fallback')
  })
})
