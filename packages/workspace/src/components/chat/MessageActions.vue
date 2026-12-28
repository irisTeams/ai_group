<script lang="ts">
const clockFormat = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit' })
const fullFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
})
</script>
<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { useToast } from '@/composables/useToast'
import Icon from '@/components/ui/Icon.vue'
const props = defineProps<{ content: string; createdAt?: string; align?: 'left' | 'right' }>()
const copied = ref(false)
const { showToast } = useToast()
let timer: ReturnType<typeof setTimeout> | undefined
const time = computed(() => {
  const date = Date.parse(props.createdAt || '')
  return Number.isFinite(date) ? { label: clockFormat.format(date), full: fullFormat.format(date) } : undefined
})
async function copy() {
  try { await navigator.clipboard.writeText(props.content); copied.value = true; clearTimeout(timer); timer = setTimeout(() => copied.value = false, 1800) }
  catch { showToast('复制失败，请手动选择文本', 'error') }
}
onUnmounted(() => clearTimeout(timer))
</script>
<template><div class="message-meta" :class="{ right: align === 'right' }"><time v-if="time" :datetime="createdAt" :title="time.full">{{ time.label }}</time><span class="message-actions"><slot /><button class="icon-button" :aria-label="copied ? '已复制' : '复制消息'" :title="copied ? '已复制' : '复制消息'" :disabled="!content" @click="copy"><Icon :name="copied ? 'check' : 'copy'" :size="14" /></button></span></div></template>
<style scoped>.right { flex-direction: row-reverse; justify-content: flex-start; }.right .message-actions { transform: translateX(4px); }.message-shell:hover .right .message-actions, .message-shell:focus-within .right .message-actions { transform: none; }</style>
