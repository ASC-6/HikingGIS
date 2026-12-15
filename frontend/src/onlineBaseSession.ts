export type OnlinePhase = 'offline' | 'connecting' | 'online' | 'fallback'
export type Release = () => void

/** Only start() may construct a provider. Stale loads can never replace local display. */
export function createOnlineBaseSession<Provider>(
  changed: (phase: OnlinePhase, message: string) => void,
  install: (provider: Provider, failed: () => void) => Release,
  timeoutMs = 12000,
) {
  let generation = 0
  let release: Release | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let running = false
  function end() {
    generation++
    running = false
    clearTimeout(timer)
    timer = undefined
    const remove = release
    release = undefined
    remove?.()
  }
  function offline() {
    end()
    changed('offline', '')
  }
  function fail(message = '在线底图不可用，已回到本地。') {
    if (!running) return
    end()
    changed('fallback', message)
  }
  async function start(load: (live: () => boolean) => Promise<Provider>) {
    end()
    running = true
    const ticket = generation
    changed('connecting', '正在连接在线影像；本地场景仍可用。')
    timer = setTimeout(() => {
      if (ticket === generation) fail('在线影像连接超时，已回到本地。')
    }, timeoutMs)
    try {
      const provider = await load(() => ticket === generation)
      if (ticket !== generation) return
      clearTimeout(timer)
      timer = undefined
      const remove = install(provider, () => {
        if (ticket === generation) fail()
      })
      if (ticket !== generation) { remove(); return }
      release = remove
      changed('online', '天地图背景已开启；保留本地路线、地形和分析图层。')
    } catch {
      if (ticket === generation) fail()
    }
  }
  return { start, offline, fail }
}
