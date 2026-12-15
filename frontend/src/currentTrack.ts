import { readonly, ref, shallowRef, shallowReadonly } from 'vue'
import { ApiError, getAnalysis, getRouteSession, getTrack, importGpx, type LocalRoute } from './api'

const STORAGE_KEY = 'hikinggis.currentTrackId.v2'
const SESSION_EXPIRED = '当前路线会话已失效，请重新导入 GPX 或从三维数据目录读取已保存路线。'

function sessionExpired(cause: unknown) {
  return cause instanceof ApiError && cause.status === 404 && cause.code === 'TRACK_NOT_FOUND'
}

async function readRoute(id: string): Promise<LocalRoute> {
  const [geometry, analysis] = await Promise.all([getTrack(id), getAnalysis(id)])
  return { ...geometry.metadata, segments: geometry.features.map(feature => ({
    segment_index: feature.properties.segment_index,
    coordinates: (feature.geometry === null ? [] : feature.geometry.type === 'Point' ? [feature.geometry.coordinates] : feature.geometry.coordinates).map(([lon, lat]) => [lon, lat]),
  })), analysis }
}

export function createCurrentTrack(storage?: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>) {
  const currentTrackId = ref<string | null>(null)
  const route = shallowRef<LocalRoute | null>(null)
  const loading = ref(false)
  const error = ref('')
  const importError = ref('')
  const checkingSession = ref(false)
  const sessionNotice = ref('')
  let pendingRestoreId: string | null = null
  let requestVersion = 0
  function persist(id: string | null) {
    try { if (id) storage?.setItem(STORAGE_KEY, id); else storage?.removeItem(STORAGE_KEY) } catch { /* 浏览器禁用存储时保留会话功能 */ }
  }
  function resetSessionCheck() {
    checkingSession.value = false
    sessionNotice.value = ''
    pendingRestoreId = null
  }
  function clear() {
    requestVersion++
    resetSessionCheck()
    currentTrackId.value = null
    route.value = null
    loading.value = false
    error.value = ''
    importError.value = ''
    persist(null)
  }
  function commit(id: string, nextRoute: LocalRoute) {
    resetSessionCheck()
    route.value = nextRoute
    currentTrackId.value = id
    error.value = ''
    importError.value = ''
    persist(id)
  }
  function expireSession() {
    clear()
    error.value = SESSION_EXPIRED
  }
  async function load(id: string) {
    const version = ++requestVersion
    resetSessionCheck()
    loading.value = true
    route.value = null
    currentTrackId.value = null
    importError.value = ''
    error.value = ''
    try {
      const nextRoute = await readRoute(id)
      if (version === requestVersion) commit(id, nextRoute)
    } catch (cause) {
      if (version !== requestVersion) return
      if (sessionExpired(cause)) expireSession()
      else error.value = cause instanceof Error ? cause.message : '无法读取路线，请重新导入。'
    } finally { if (version === requestVersion) loading.value = false }
  }
  async function checkSession(id: string, restoring: boolean) {
    const version = ++requestVersion
    checkingSession.value = true
    if (restoring) loading.value = true
    try {
      const { active } = await getRouteSession(id)
      if (version !== requestVersion) return
      if (active === false) {
        expireSession()
        return
      }
      if (active !== true) throw new Error('路线会话响应无效')
      if (restoring) {
        const nextRoute = await readRoute(id)
        if (version === requestVersion) commit(id, nextRoute)
      } else sessionNotice.value = ''
    } catch (cause) {
      if (version !== requestVersion) return
      if (sessionExpired(cause)) expireSession()
      else {
        sessionNotice.value = restoring
          ? '暂时无法恢复上次路线，请重试。'
          : '暂时无法核对本机路线会话，已保留当前路线；可重试或切回页面后再检查。'
      }
    } finally {
      if (version === requestVersion) {
        checkingSession.value = false
        if (restoring) loading.value = false
      }
    }
  }
  async function importFile(file: File) {
    const version = ++requestVersion
    checkingSession.value = false
    importError.value = ''
    error.value = ''
    loading.value = true
    try {
      const result = await importGpx(file)
      if (version !== requestVersion) return false
      const nextRoute = await readRoute(result.track_id)
      if (version !== requestVersion) return false
      commit(result.track_id, nextRoute)
      return true
    } catch (cause) {
      if (version === requestVersion) {
        importError.value = cause instanceof Error ? cause.message : '导入失败，请重试。'
      }
      return false
    } finally { if (version === requestVersion) loading.value = false }
  }
  async function restore() {
    if (currentTrackId.value || loading.value || checkingSession.value) return
    try { pendingRestoreId = storage?.getItem(STORAGE_KEY) ?? null } catch { /* 无持久化存储 */ }
    await revalidate()
  }
  async function revalidate() {
    const id = currentTrackId.value ?? pendingRestoreId
    if (id && !loading.value && !checkingSession.value) await checkSession(id, !currentTrackId.value)
  }
  return {
    currentTrackId: readonly(currentTrackId), route: shallowReadonly(route), loading: readonly(loading),
    error: readonly(error), importError: readonly(importError),
    checkingSession: readonly(checkingSession), sessionNotice: readonly(sessionNotice),
    importFile, restore, revalidate, load, clear,
  }
}

// 不存储坐标、文件内容或旧指标，只恢复一个须经后端验证的 ID。
let storage: Storage | undefined
try { storage = globalThis.localStorage } catch { /* 隐私模式 */ }
export const currentTrack = createCurrentTrack(storage)
