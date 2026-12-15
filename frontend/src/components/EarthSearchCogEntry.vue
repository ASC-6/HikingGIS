<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiError, sentinelRequest } from '../api'
import { formatBytes } from '../sentinel'
import { cogFailure, cogMode, matchesCogPlan, type CogMode, type CogPlan, type CogStatus } from '../earthSearchCogApproval'

type Observation = {
  phase: 'reading' | 'registering' | 'registered' | 'failed' | 'cancelled' | 'awaiting_confirmation' | 'unconfirmed'
  body_bytes: number; pending: number; product_id?: string; reason?: string
}
type Receipt = { product_id: string; body_bytes: number }
const emit = defineEmits<{ registered: [] }>()
const endpoint = '/earth-search/cog'
const status = ref<CogStatus>()
const item = ref('')
const mode = computed(() => cogMode(status.value))
const spent = ref(false)
const plan = ref<CogPlan>()
const confirmed = ref(false)
const running = ref('')
const planning = ref(false)
const command = ref('')
let approvalDeadline = 0
let observationDeadline = 0
let submissionMode: CogMode | undefined
const transferred = ref(0)
const pending = ref(0)
const message = ref('正在检查本机 COG 入口。')
let disposed = false
let timer: number | undefined

function stopPolling() {
  if (timer !== undefined) window.clearTimeout(timer)
  timer = undefined
}

function invalidatePlan(text: string) {
  plan.value = undefined
  confirmed.value = false
  stopPolling()
  message.value = text
}

async function watchPlan(id: string) {
  if (disposed || plan.value?.plan_id !== id) return
  if (window.performance.now() >= approvalDeadline) {
    invalidatePlan('计划已过期，未从此页面确认读取。')
    return
  }
  try {
    const state = await sentinelRequest<Observation>(endpoint + '/' + encodeURIComponent(id))
    if (disposed || plan.value?.plan_id !== id) return
    if (state.phase !== 'awaiting_confirmation') {
      if (plan.value.mode === 'authorized_https') spent.value = true
      invalidatePlan('计划已使用或状态已变化，不会再次提交。请核对产品库。')
      return
    }
  } catch (cause) {
    if (disposed || plan.value?.plan_id !== id) return
    if (cause instanceof ApiError && (cause.status === 404 || cause.status === 409 || cause.status === 503)) {
      invalidatePlan('计划不可用或已过期，未从此页面确认读取。')
      return
    }
  }
  if (!disposed && plan.value?.plan_id === id) timer = window.setTimeout(() => { void watchPlan(id) }, 2000)
}

async function prepare() {
  const selected = item.value
  const expectedMode = mode.value
  if (!selected || !expectedMode || planning.value || plan.value || running.value || spent.value) return
  planning.value = true
  transferred.value = pending.value = 0
  message.value = '正在核对本地资格记录，尚未读取原件。'
  try {
    const current = await sentinelRequest<CogStatus>(endpoint + '/status')
    if (disposed) return
    status.value = current
    if (cogMode(current) !== expectedMode || !current.qualified_items.includes(selected)) {
      message.value = '入口权限或景号已变化，本次未生成计划。'
      return
    }
    const requestedAt = window.performance.now()
    const next = await sentinelRequest<CogPlan>(endpoint + '/plan', { item_id: selected })
    if (disposed || !matchesCogPlan(next, current, selected)) {
      if (/^[a-f0-9]{32}$/.test(next?.plan_id)) void requestCancel(next.plan_id)
      if (!disposed) message.value = '计划与当前权限、景号或三波段预算不一致，不会提交。'
      return
    }
    plan.value = next
    approvalDeadline = requestedAt + next.approval_ttl_s * 1000
    confirmed.value = false
    message.value = '请核对景号、用途和一次性响应正文预算。'
    timer = window.setTimeout(() => { void watchPlan(next.plan_id) }, 1000)
  } catch (cause) {
    if (!disposed) message.value = cause instanceof Error ? cogFailure(cause.message) : '无法生成读取计划。'
  } finally { if (!disposed) planning.value = false }
}
async function requestCancel(id: string) {
  try { return await sentinelRequest<{ cancelled: boolean }>(endpoint + '/' + encodeURIComponent(id) + '/cancel', {}) }
  catch { return null }
}
async function cancel() {
  const id = plan.value?.plan_id ?? running.value
  if (!id) return
  const result = await requestCancel(id)
  if (disposed) return
  if (result?.cancelled && plan.value?.plan_id === id) {
    invalidatePlan('已取消未使用的读取计划。')
  } else if (result?.cancelled) message.value = '已请求取消，等待安全停止。'
  else message.value = '未确认取消。若已进入登记，正在核验结果。'
}
function finish(text: string, registered = false) {
  running.value = ''
  stopPolling()
  message.value = text
  if (registered) emit('registered')
  if (submissionMode === 'authorized_https') spent.value = true
  submissionMode = undefined
}
async function observe(id: string) {
  if (disposed || running.value !== id) return
  if (window.performance.now() >= observationDeadline) {
    finish('停止等待状态。请先核对产品库，不要重复提交。')
    return
  }
  try {
    const state = await sentinelRequest<Observation>(endpoint + '/' + encodeURIComponent(id))
    if (disposed || running.value !== id) return
    transferred.value = state.body_bytes
    pending.value = state.pending
    if (state.phase === 'registered') { finish('已登记，产品库编号：' + state.product_id, true); return }
    if (state.phase === 'failed') {
      const fallback = '读取失败，未重试；请查看本机记录。'
      finish(state.reason ? cogFailure(state.reason, command.value || fallback) : command.value || fallback)
      return
    }
    if (state.phase === 'cancelled') { finish('已取消，未确认登记；请按需核对产品库。'); return }
    if (state.phase === 'unconfirmed') { finish('结果未确认。请先核对产品库，不要重复提交。'); return }
    if (state.phase === 'awaiting_confirmation' && command.value) { finish(command.value); return }
    if (state.phase === 'registering') message.value = '原件已核验，正在登记本机影像产品。'
    else if (state.phase === 'reading') message.value = submissionMode === 'authorized_https'
      ? '正在一次性读取已授权的三个公网原件。' : '正在读取三个本地 Mock 原件。'
  } catch {
    // A dropped status response does not settle a one-shot command.
    if (!disposed && running.value === id) {
      message.value = '状态连接暂时中断，正在重新查询；不会重复确认。'
    }
  }
  if (!disposed && running.value === id) timer = window.setTimeout(() => { void observe(id) }, 750)
}

async function submit() {
  const approval = plan.value
  if (!approval || !confirmed.value || running.value || spent.value || !matchesCogPlan(approval, status.value, item.value)) return
  if (window.performance.now() >= approvalDeadline) {
    invalidatePlan('计划已过期，不会提交。')
    return
  }
  stopPolling()
  submissionMode = approval.mode
  observationDeadline = window.performance.now() + (approval.transfer_ttl_s + 30) * 1000
  const id = approval.plan_id
  plan.value = undefined
  confirmed.value = false
  running.value = id
  command.value = ''
  message.value = '已提交一次性确认，等待服务器处理。'
  timer = window.setTimeout(() => { void observe(id) }, 300)
  try {
    const receipt = await sentinelRequest<Receipt>(endpoint + '/confirm', {
      confirmed: true, plan_id: id, plan_sha256: approval.plan_sha256,
      purpose: approval.purpose, budget_bytes: approval.budget_bytes,
    })
    if (!disposed && running.value === id) {
      transferred.value = receipt.body_bytes
      finish('已登记，产品库编号：' + receipt.product_id, true)
    }
  } catch (cause) {
    if (!disposed && running.value === id) {
      command.value = cause instanceof Error ? cause.message : '请求结果未知。'
      if (cause instanceof ApiError && cause.code === 'COG_PLAN_STALE') {
        finish('计划已过期、取消或使用，不会再次提交。')
        return
      }
      message.value = '正在核对本次请求状态，不重试确认。'
    }
  }
}

onMounted(async () => {
  try {
    const value = await sentinelRequest<CogStatus>(endpoint + '/status')
    if (disposed) return
    status.value = value
    message.value = mode.value === 'mock' ? '本地 Mock 演练，不联系 Earth Search 资产服务器。' :
      mode.value === 'authorized_https' ? '服务器已开放一次性授权模式；只核对计划不会下载。' :
        '在线 COG 下载尚未开放；目录只显示元数据。'
  } catch {
    if (!disposed) message.value = '未能读取权限状态，COG 入口保持禁用。'
  }
})
onBeforeUnmount(() => {
  disposed = true
  stopPolling()
  const id = plan.value?.plan_id ?? running.value
  if (id) void requestCancel(id)
})
</script>

<template>
  <section
    class="earth-cog-entry"
    aria-label="Earth Search 三波段 COG"
  >
    <h3>三波段 COG 原件</h3>
    <p role="status">
      {{ message }}
    </p>
    <template v-if="mode || running">
      <label>
        景号（{{ mode === 'authorized_https' ? '公网单次授权' : '本地 Mock' }}）
        <select
          v-model="item"
          :disabled="spent || planning || !!plan || !!running"
        >
          <option value="">选择 Item</option>
          <option
            v-for="choice in status?.qualified_items ?? []"
            :key="choice"
            :value="choice"
          >
            {{ choice }}
          </option>
        </select>
      </label>
      <button
        type="button"
        :disabled="!item || spent || planning || !!plan || !!running"
        @click="prepare"
      >
        核对读取计划
      </button>
      <fieldset v-if="plan">
        <legend>{{ plan.public_download ? '确认真实公网下载（仅一次）' : '确认本地 Mock 读取（仅一次）' }}</legend>
        <p>景号：{{ plan.item_id }}。用途：{{ plan.public_download ? '生成并登记隔离的真彩色影像' : '生成本地 Mock 真彩色产品' }}。</p>
        <p>仅 B04、B03、B02，各读取一次。累计 HTTP 响应正文上限：{{ plan.budget_bytes }} 字节（{{ formatBytes(plan.budget_bytes) }}），不含响应头等传输开销。计划 {{ plan.approval_ttl_s }} 秒内有效；传输上限 {{ plan.transfer_ttl_s }} 秒。不自动重试，不续传。</p>
        <details>
          <summary>三波段版本和 SHA-256</summary>
          <ul>
            <li
              v-for="asset in plan.assets"
              :key="asset.band"
            >
              {{ asset.band }}：{{ asset.size_bytes }} 字节；{{ asset.etag }}；{{ asset.sha256 }}
            </li>
          </ul>
        </details>
        <label><input
          v-model="confirmed"
          type="checkbox"
        >我已核对景号、三个波段和正文预算；{{ plan.public_download ? '同意本次真实公网读取' : '同意本次本地 Mock 读取' }}</label>
        <button
          type="button"
          :disabled="!confirmed"
          @click="submit"
        >
          {{ plan.public_download ? '确认公网下载并登记' : '确认 Mock 读取并登记' }}
        </button>
      </fieldset>
      <button
        v-if="plan || running"
        type="button"
        @click="cancel"
      >
        取消 COG 读取
      </button>
      <p v-if="running || transferred > 0">
        已读取 {{ transferred }} 字节<span v-if="pending">；已预留、尚未确认 {{ pending }} 字节</span>
      </p>
    </template>
  </section>
</template>

<style scoped>
.earth-cog-entry { border-top: 1px solid var(--line); margin-top: 12px; padding-top: 8px; overflow-wrap: anywhere; }
.earth-cog-entry h3 { margin: 0; font-size: 1rem; }
.earth-cog-entry fieldset { min-width: 0; border: 1px solid var(--line); margin-block: 6px; }
.earth-cog-entry label { display: block; margin-block: 4px; }
.earth-cog-entry select { max-width: 100%; }
</style>
