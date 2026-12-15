<script setup lang="ts">
import { ref } from 'vue'
import { selectBasemap, tiandituKeyStore } from '../tiandituKeyStore'

defineProps<{ disabled?: boolean; label: string }>()

const host = window.location.hostname
const port = window.location.port
const saved = tiandituKeyStore.value
const draft = ref('')
const editing = ref(false)
const notice = ref('')
function edit() { draft.value = ''; editing.value = true; notice.value = '' }
function save() {
  if (!tiandituKeyStore.save(draft.value)) { notice.value = '浏览器未能保存 Key，可选「仅本次启用」。'; return }
  draft.value = ''; editing.value = false; notice.value = '已保存，点击启用后才请求瓦片。'
}
function forget() {
  selectBasemap()
  notice.value = tiandituKeyStore.forget() ? '已忘记此浏览器保存的 Key。' : '未能删除，请检查浏览器存储设置。'
  draft.value = ''; editing.value = false
}
function activateOnce() {
  const key = draft.value.trim()
  draft.value = ''; editing.value = false
  if (key) selectBasemap(key, true)
}
</script>

<template>
  <div class="tdt-key-controls">
    <p>请在天地图 API 管理页核对白名单域名 <strong>{{ host }}</strong>。{{ host === '127.0.0.1' ? '' : '与 127.0.0.1 不同。' }}</p>
    <p v-if="!saved">
      当前站点{{ port ? '（端口 ' + port + '）' : '' }}未保存 Key。其他端口的 Key 不会自动带入。
    </p>
    <p>二维和三维共用设置。启用后会请求可反映视区的瓦片，不发送 GPX 文件。保存后再启用将记住在线偏好。</p>
    <template v-if="saved && !editing">
      <p>此浏览器已保存 Key，二维和三维共用。</p>
      <div class="tdt-key-actions">
        <button
          type="button"
          :disabled="disabled"
          @click="selectBasemap(saved)"
        >
          {{ label }}
        </button>
        <button
          type="button"
          @click="edit"
        >
          更换 Key
        </button>
        <button
          type="button"
          @click="forget"
        >
          忘记 Key
        </button>
      </div>
    </template>
    <template v-else>
      <label>天地图浏览器端 Key
        <input
          v-model="draft"
          type="password"
          autocomplete="off"
          spellcheck="false"
        >
      </label>
      <div class="tdt-key-actions">
        <button
          type="button"
          :disabled="!draft.trim()"
          @click="save"
        >
          保存到此浏览器
        </button>
        <button
          type="button"
          :disabled="disabled || !draft.trim()"
          @click="activateOnce"
        >
          仅本次启用
        </button>
        <button
          v-if="saved"
          type="button"
          @click="editing = false; draft = ''"
        >
          取消
        </button>
      </div>
      <small>仅保存在当前站点。共享电脑请选「仅本次启用」。</small>
    </template>
    <p
      v-if="notice"
      role="status"
    >
      {{ notice }}
    </p>
  </div>
</template>

<style scoped>
.tdt-key-controls input { width: 100%; min-height: 2rem; display: block; max-width: 100%; box-sizing: border-box; }
.tdt-key-controls small { display: block; margin-top: 6px; }
.tdt-key-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
</style>
