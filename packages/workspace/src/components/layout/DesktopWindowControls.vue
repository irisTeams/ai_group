<script setup lang="ts">
import { useDesktop } from '@/composables/useDesktop'
const { bridge, desktopState } = useDesktop()
defineEmits<{ close: [] }>()
</script>

<template>
  <div class="window-controls" aria-label="窗口控制">
    <button aria-label="最小化窗口" title="最小化" @click="bridge?.minimize()"><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M1 6.5h10" /></svg></button>
    <button :aria-label="desktopState.maximized ? '还原窗口' : '最大化窗口'" :title="desktopState.maximized ? '还原' : '最大化'" @click="bridge?.maximize()"><svg viewBox="0 0 12 12" aria-hidden="true"><path v-if="desktopState.maximized" d="M3.5 3.5V1.5h7v7h-2m-7-5h7v7h-7z" /><path v-else d="M1.5 1.5h9v9h-9z" /></svg></button>
    <button class="window-close" aria-label="关闭窗口" title="关闭" @click="$emit('close')"><svg viewBox="0 0 12 12" aria-hidden="true"><path d="m2 2 8 8M10 2l-8 8" /></svg></button>
  </div>
</template>

<style scoped>
.window-controls { display: flex; align-self: flex-start; flex-shrink: 0; height: 46px; margin-left: 14px; app-region: no-drag; }
.window-controls button { display: grid; place-items: center; width: 46px; border: 0; background: transparent; color: var(--gray-700); transition: background 140ms, color 140ms; }
.window-controls button:hover { background: var(--gray-100); color: var(--gray-950); }
.window-controls button:focus-visible { outline-offset: -4px; }
.window-controls button.window-close:hover { background: var(--tint-c6453c); color: var(--gray-0); }
.window-controls svg { width: 12px; height: 12px; fill: none; stroke: currentColor; stroke-width: 1; }
</style>
