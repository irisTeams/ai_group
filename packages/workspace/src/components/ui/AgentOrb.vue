<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, useTemplateRef } from 'vue'
import { createOrbRenderer } from '@/components/ui/orb/renderer'

const canvas = useTemplateRef<HTMLCanvasElement>('canvas')
const available = ref(false)
let dispose: (() => void) | undefined

onMounted(() => {
  if (canvas.value) dispose = createOrbRenderer(canvas.value, value => { available.value = value })
})
onBeforeUnmount(() => dispose?.())
</script>

<template>
  <span class="agent-orb" aria-hidden="true">
    <img v-if="!available" class="orb-fallback" src="/brand/agent-orb.png" alt="" width="128" height="128" />
    <canvas ref="canvas" :class="{ 'is-ready': available }" tabindex="-1" />
  </span>
</template>

<style scoped>
.agent-orb { position: relative; display: block; flex-shrink: 0; width: 64px; height: 64px; pointer-events: none; }
canvas, .orb-fallback { position: absolute; inset: 0; display: block; width: 100%; height: 100%; }
canvas { visibility: hidden; }
canvas.is-ready { visibility: visible; }
</style>
