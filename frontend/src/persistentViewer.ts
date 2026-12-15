/** Owns one graphics instance for the application, including async initialization. */
export function createPersistentViewer<T extends { destroy(): unknown }>() {
  let value: T | undefined
  let pending: Promise<T | undefined> | undefined
  let generation = 0
  return {
    get: () => value,
    ensure(create: () => Promise<T>): Promise<T | undefined> {
      if (value) return Promise.resolve(value)
      if (pending) return pending
      const started = generation
      pending = create().then(instance => {
        if (started !== generation) { instance.destroy(); return undefined }
        value = instance
        return instance
      }).finally(() => { if (started === generation) pending = undefined })
      return pending
    },
    dispose() {
      generation += 1
      const previous = value
      value = undefined
      pending = undefined
      previous?.destroy()
    },
  }
}
