<script setup lang="ts">
import { ref, useId, onMounted, onBeforeUnmount } from 'vue'
defineProps<{ label: string; explanation: string; calculation?: string }>()
const id = useId()
const trigger = ref<globalThis.HTMLButtonElement | null>(null)
const tip = ref<globalThis.HTMLDivElement | null>(null)
const opened = ref(false)
let pinned = false
let timer: ReturnType<typeof globalThis.setTimeout> | undefined
function close() { tip.value?.hidePopover(); opened.value = false; pinned = false }
function open() {
  globalThis.clearTimeout(timer)
  if (!tip.value || !trigger.value) return
  tip.value.showPopover(); opened.value = true
  const anchor = trigger.value.getBoundingClientRect()
  const box = tip.value.getBoundingClientRect()
  tip.value.style.left = `${Math.max(8, Math.min(anchor.left, document.documentElement.clientWidth - box.width - 8))}px`
  tip.value.style.top = `${Math.max(8, anchor.bottom + box.height + 8 <= window.innerHeight ? anchor.bottom + 8 : anchor.top - box.height - 8)}px`
}
function leave() { if (!pinned) timer = globalThis.setTimeout(close, 180) }
function click() { if (pinned) close(); else { pinned = true; open() } }
function key(event: globalThis.KeyboardEvent) { if (event.key === 'Escape') close() }
function outside(event: globalThis.PointerEvent) { if (!trigger.value?.contains(event.target as globalThis.Node) && !tip.value?.contains(event.target as globalThis.Node)) close() }
onMounted(() => { window.addEventListener('resize', close); window.addEventListener('keydown', key); document.addEventListener('pointerdown', outside); document.addEventListener('scroll', close, true) })
onBeforeUnmount(() => { globalThis.clearTimeout(timer); window.removeEventListener('resize', close); window.removeEventListener('keydown', key); document.removeEventListener('pointerdown', outside); document.removeEventListener('scroll', close, true) })
</script>

<template>
  <button
    ref="trigger"
    type="button"
    class="metric-help"
    :aria-label="`${label}说明`"
    :aria-describedby="opened ? id : undefined"
    :aria-expanded="opened"
    @mouseenter="open"
    @mouseleave="leave"
    @focus="open"
    @blur="close"
    @click="click"
  >
    <span aria-hidden="true">?</span>
  </button>
  <div
    :id="id"
    ref="tip"
    popover="manual"
    role="tooltip"
    class="metric-tooltip"
    @mouseenter="open"
    @mouseleave="leave"
  >
    <strong>{{ label }}</strong>
    <p><b>通俗解释：</b>{{ explanation }}</p>
    <p v-if="calculation">
      <b>计算/统计口径：</b>{{ calculation }}
    </p>
  </div>
</template>
