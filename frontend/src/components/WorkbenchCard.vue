<script setup lang="ts">
defineProps<{ title: string; open?: boolean }>()
</script>

<template>
  <details
    class="workbench-card"
    :open="open"
  >
    <summary class="workbench-card-title">
      {{ title }}
    </summary>
    <div class="workbench-card-content">
      <slot />
    </div>
  </details>
</template>

<style>
.card-workbench .gis-sidebar {
  background: var(--gis-map-paper);
}

.workbench-card {
  margin: 10px 10px 0;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--paper);
  overflow-wrap: anywhere;
}

.workbench-card:last-of-type {
  margin-bottom: 10px;
}

.workbench-card-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 44px;
  gap: 10px;
  padding: 10px 13px;
  border-radius: 11px;
  list-style: none;
  font-size: 15px;
  font-weight: 650;
  line-height: 1.35;
  cursor: pointer;
}

.workbench-card-title::-webkit-details-marker {
  display: none;
}

.workbench-card-title::after {
  content: '';
  flex: 0 0 7px;
  width: 7px;
  height: 7px;
  margin-right: 2px;
  border-right: 1.5px solid var(--gis-muted);
  border-bottom: 1.5px solid var(--gis-muted);
  transform: rotate(-45deg);
}

.workbench-card[open] > .workbench-card-title::after {
  transform: translateY(-2px) rotate(45deg);
}

.workbench-card-title:hover {
  background: var(--gis-map-paper);
}

.workbench-card-title:focus-visible {
  outline-offset: -3px;
}

.workbench-card-content {
  padding: 0 13px 13px;
  font-size: 13px;
  line-height: 1.55;
}

.workbench-card-content p {
  margin: 8px 0;
}

.workbench-card-content > :first-child {
  margin-top: 0;
}

.workbench-card-content > :last-child {
  margin-bottom: 0;
}

.workbench-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-block: 8px;
}

.workbench-status {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--gis-map-paper);
}
</style>
