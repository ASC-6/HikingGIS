import { computed, ref, readonly } from 'vue'

export const TIANDITU_LOCAL_KEY = 'hikinggis.tianditu.browserKey.v1'

export function createTiandituKeyStore(storage: () => Storage) {
  const value = ref('')
  function refresh() {
    try { value.value = storage().getItem(TIANDITU_LOCAL_KEY)?.trim() ?? '' }
    catch { value.value = '' }
  }
  function save(raw: string) {
    const key = raw.trim()
    if (!key) return false
    try { storage().setItem(TIANDITU_LOCAL_KEY, key); value.value = key; return true }
    catch { return false }
  }
  function forget() {
    try { storage().removeItem(TIANDITU_LOCAL_KEY); value.value = ''; return true }
    catch { return false }
  }
  refresh()
  return { value: readonly(value), save, forget, refresh }
}

export const tiandituKeyStore = createTiandituKeyStore(() => window.localStorage)
if (typeof window !== 'undefined') {
  window.addEventListener('storage', event => {
    if (event.key === TIANDITU_LOCAL_KEY || event.key === null) tiandituKeyStore.refresh()
  })
}

// Saving a credential alone never grants network permission.
const preference = 'hikinggis.basemap.v1'
const temporary = ref('')
const remembered = ref(false)
function syncPreference() {
  try { remembered.value = window.localStorage.getItem(preference) === 'tianditu' }
  catch { remembered.value = false }
}
export const basemapKey = computed(() => temporary.value || (remembered.value ? tiandituKeyStore.value.value : ''))
export function selectBasemap(key = '', once = false) {
  temporary.value = once ? key : ''
  remembered.value = !!key && !once
  try {
    if (remembered.value) window.localStorage.setItem(preference, 'tianditu')
    else window.localStorage.removeItem(preference)
  } catch { /* the choice remains in this tab */ }
}
if (typeof window !== 'undefined') {
  syncPreference()
  window.addEventListener('storage', e => {
    if (e.key === preference || e.key === null) { temporary.value = ''; syncPreference() }
  })
}
