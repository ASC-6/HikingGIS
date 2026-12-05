import { readonly, ref, shallowRef, shallowReadonly } from 'vue'
import { ApiError, getAnalysis, getRouteSession, getTrack, importGpx, type LocalRoute } from './api'

const STORAGE_KEY = 'hikinggis.currentTrackId.v2'
const SESSION_EXPIRED = '当前路线会话已失效，请重新导入 GPX 或从三维数据目录读取已保存路线。'
export function createCurrentTrack(storage?: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>) {
  const currentTrackId = ref<string | null>(null)
  const route = shallowRef<LocalRoute | null>(null)
  const loading = ref(false)
  const error = ref('')
  let requestVersion = 0
  function persist(id: string | null) {
    try { if (id) storage?.setItem(STORAGE_KEY, id); else storage?.removeItem(STORAGE_KEY) } catch { /* 浏览器禁用存储时保留会话功能 */ }
  }
  function clear() {
    requestVersion++
    currentTrackId.value = null
    route.value = null
    loading.value = false
    error.value = ''
    persist(null)
  }
  async function load(id: string, checkSession = false) {
    const version = ++requestVersion
    loading.value = true
    const existing = checkSession && currentTrackId.value === id ? route.value : null
    if (!existing) {
      route.value = null
      currentTrackId.value = null
    }
    error.value = ''
    try {
      if (checkSession) {
        const { active } = await getRouteSession(id)
        if (version !== requestVersion) return
        if (!active) {
          clear()
          error.value = SESSION_EXPIRED
          return
        }
        if (existing) return
      }
      const [geometry, analysis] = await Promise.all([getTrack(id), getAnalysis(id)])
      if (version !== requestVersion) return
      route.value = { ...geometry.metadata, segments: geometry.features.map(feature => ({
        segment_index: feature.properties.segment_index,
        coordinates: (feature.geometry === null ? [] : feature.geometry.type === 'Point' ? [feature.geometry.coordinates] : feature.geometry.coordinates).map(([lon, lat]) => [lon, lat]),
      })), analysis }
      currentTrackId.value = id
      persist(id)
    } catch (cause) {
      if (version !== requestVersion) return
      route.value = null
      currentTrackId.value = null
      const expired = cause instanceof ApiError && cause.status === 404 && cause.code === 'TRACK_NOT_FOUND'
      if (expired) persist(null)
      error.value = expired ? SESSION_EXPIRED : cause instanceof Error ? cause.message : '无法读取路线，请重新导入。'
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
    try { const id = storage?.getItem(STORAGE_KEY); if (id) await load(id, true) } catch { /* 无持久化存储 */ }
  }
  async function revalidate() {
    if (currentTrackId.value && !loading.value) await load(currentTrackId.value, true)
  }
  return { currentTrackId: readonly(currentTrackId), route: shallowReadonly(route), loading: readonly(loading), error: readonly(error), importFile, restore, revalidate, load, clear }
}

// 不存储坐标、文件内容或旧指标，只恢复一个须经后端验证的 ID。
let storage: Storage | undefined
try { storage = globalThis.localStorage } catch { /* 隐私模式 */ }
export const currentTrack = createCurrentTrack(storage)
