<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ status: string; label?: string }>()
const state = computed(() => ['failed', 'error', 'interrupted'].includes(props.status) ? 'error'
  : ['ready', 'complete', 'done', 'success'].includes(props.status) ? 'success'
  : ['queued', 'pending', 'planning'].includes(props.status) ? 'pending'
  : ['cancelled', 'empty', 'legacy', 'not_configured', 'partial', 'blocked'].includes(props.status) ? 'idle' : 'running')
</script>
<template>
  <span class="status-ring" :class="state" :role="label ? 'img' : undefined" :aria-label="label" :aria-hidden="label ? undefined : true">
    <svg viewBox="0 0 20 20" fill="none"><circle cx="10" cy="10" r="7.4" stroke="currentColor" stroke-width="1.35" /><path v-if="state === 'success'" d="m6.8 10 2.1 2.2 4.3-4.5" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round" /><path v-if="state === 'error'" d="m7.5 7.5 5 5m0-5-5 5" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" /></svg>
  </span>
</template>
<style scoped>
.status-ring { width: 18px; height: 18px; display: inline-flex; flex: 0 0 18px; color: var(--text-tertiary); }.status-ring svg { width: 100%; height: 100%; }.success { color: var(--tint-527564); }.error { color: var(--color-danger); }.running circle { stroke-dasharray: 35 12; transform-origin: center; animation: ring-turn 1s linear infinite; }.pending circle { animation: ring-pulse 1.5s ease-in-out infinite; }.idle circle { opacity: .5; }
@keyframes ring-turn { to { transform: rotate(360deg); } } @keyframes ring-pulse { 50% { opacity: .3; } }
@media(prefers-reduced-motion: reduce) { .running circle, .pending circle { animation: none; } }
</style>
