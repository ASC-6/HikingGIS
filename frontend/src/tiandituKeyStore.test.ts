import { expect, it } from 'vitest'
import { createTiandituKeyStore, TIANDITU_LOCAL_KEY } from './tiandituKeyStore'

it('saves only on explicit action and survives a new view; forgetting removes it', () => {
  const items = new Map<string, string>()
  const storage = () => ({ getItem: (k: string) => items.get(k), setItem: (k: string, v: string) => items.set(k, v), removeItem: (k: string) => items.delete(k) }) as unknown as Storage
  const first = createTiandituKeyStore(storage)
  expect(first.value.value).toBe('')
  expect(first.save('  fixture  ')).toBe(true)
  const next = createTiandituKeyStore(storage)
  expect(next.value.value).toBe('fixture')
  expect(next.forget()).toBe(true)
  first.refresh()
  expect(first.value.value).toBe('')
  expect(items.has(TIANDITU_LOCAL_KEY)).toBe(false)
})
it('does not report a save if local access is blocked', () => {
  const blocked = createTiandituKeyStore(() => { throw new Error('blocked') })
  expect(blocked.save('fixture')).toBe(false)
  expect(blocked.value.value).toBe('')
})
