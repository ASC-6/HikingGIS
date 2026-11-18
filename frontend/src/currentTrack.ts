import { readonly, ref, shallowRef, shallowReadonly } from 'vue'
import { getAnalysis, getTrack, importGpx, type LocalRoute } from './api'

const STORAGE_KEY = 'hikinggis.currentTrackId.v2'
export function createCurrentTrack(storage?: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>) {
  const currentTrackId = ref<string | null>(null)
  const route = shallowRef<LocalRoute | null>(null)
  const loading = ref(false)
  const error = ref('')
  let requestVersion = 0
  function persist(id: string | null) {
    try { if (id) storage?.setItem(STORAGE_KEY, id); else storage?.removeItem(STORAGE_KEY) } catch { /* 浏览器禁用存储时保留会话功能 */ }
  }
  async function load(id: string) {
    const version = ++requestVersion
    loading.value = true
    route.value = null
    error.value = ''
    currentTrackId.value = id
    try {
      const [geometry, analysis] = await Promise.all([getTrack(id), getAnalysis(id)])
      if (version !== requestVersion) return
      route.value = { ...geometry.metadata, segments: geometry.features.map(feature => ({
        segment_index: feature.properties.segment_index,
        coordinates: (feature.geometry === null ? [] : feature.geometry.type === 'Point' ? [feature.geometry.coordinates] : feature.geometry.coordinates).map(([lon, lat]) => [lon, lat]),
      })), analysis }
      persist(id)
    } catch (cause) {
      if (version !== requestVersion) return
      route.value = null
      currentTrackId.value = null
      persist(null)
      error.value = cause instanceof Error ? cause.message : '无法读取路线，请重新导入。'
    } finally { if (version === requestVersion) loading.value = false }
  }
  async function importFile(file: File) {
    const version = ++requestVersion
    route.value = null
    currentTrackId.value = null
    persist(null)
    error.value = ''
    loading.value = true
    try {
      const result = await importGpx(file)
      if (version === requestVersion) await load(result.track_id)
    } catch (cause) {
      if (version === requestVersion) {
        error.value = cause instanceof Error ? cause.message : '导入失败，请重试。'
        loading.value = false
      }
    }
  }
  async function restore() {
    try { const id = storage?.getItem(STORAGE_KEY); if (id) await load(id) } catch { /* 无持久化存储 */ }
  }
  return { currentTrackId: readonly(currentTrackId), route: shallowReadonly(route), loading: readonly(loading), error: readonly(error), importFile, restore, load }
}

// 不存储坐标、文件内容或旧指标，只恢复一个须经后端验证的 ID。
let storage: Storage | undefined
try { storage = globalThis.localStorage } catch { /* 隐私模式 */ }
export const currentTrack = createCurrentTrack(storage)
