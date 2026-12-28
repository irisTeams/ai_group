<script setup lang="ts">
import { formatBytes } from '@/utils/attachmentFiles'
import { onMounted, ref } from 'vue'
import type { ChatAttachment } from '@/types/attachments'
import { apiUrl, request } from '@/api'
import { errorMessage } from '@/api/errors'
import Icon from '@/components/ui/Icon.vue'
const props = defineProps<{ attachment: ChatAttachment }>()
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement>()
const text = ref(''), error = ref('')
const downloading = ref(false), downloadError = ref('')
const nextOffset = ref<number | null>(0), loading = ref(false)
async function loadPreview() {
  if (loading.value) return
  error.value = ''
  if (props.attachment.kind === 'image' || nextOffset.value === null) return
  loading.value = true
  try {
    const result = await request<{ text: string; next_offset: number | null }>(`/api/attachments/${props.attachment.id}?offset=${nextOffset.value}`)
    text.value += result.text; nextOffset.value = result.next_offset
  } catch (e) { error.value = errorMessage(e, '文档预览失败') }
  finally { loading.value = false }
}
async function downloadAttachment() {
  downloading.value = true
  downloadError.value = ''
  try {
    const response = await fetch(apiUrl(`/api/attachments/${props.attachment.id}/content?download=true`))
    if (!response.ok) throw new Error()
    const url = URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = url
    link.download = props.attachment.kind === 'image' ? props.attachment.name.replace(/\.[^.]+$/, '') + '.jpg' : props.attachment.name
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch { downloadError.value = '下载失败，请重试' }
  finally { downloading.value = false }
}
onMounted(() => {
  dialog.value?.showModal()
  void loadPreview()
})
</script>
<template>
  <Teleport to="body"><dialog ref="dialog" class="attachment-dialog" aria-labelledby="attachment-title" @close="emit('close')" @click="event => { if (event.target === dialog) dialog?.close() }">
    <header><span><Icon :name="attachment.kind === 'image' ? 'image' : 'proposal'" :size="20" /><strong id="attachment-title">{{ attachment.name }}</strong></span><button class="icon-button" aria-label="关闭附件预览" autofocus @click="dialog?.close()"><Icon name="x" /></button></header>
    <div class="attachment-view" :aria-busy="loading">
      <img v-if="attachment.kind === 'image' && !error" :src="apiUrl(`/api/attachments/${attachment.id}/content`)"
        :alt="attachment.name" @error="error = '图片加载失败'" />
      <pre v-if="text">{{ text }}</pre>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-else-if="loading && !text" role="status">正在打开文档…</p>
      <button v-if="error || (text && nextOffset !== null)" class="load-more" :disabled="loading" @click="loadPreview">
        {{ error ? '重试预览' : loading ? '正在加载…' : '继续预览正文' }}
      </button>
    </div>
    <footer><span>{{ formatBytes(attachment.size) }} · {{ attachment.kind === 'image' ? '图片预览' : '提取的文档正文' }}<small v-if="downloadError" role="alert">{{ downloadError }}</small></span><button :disabled="downloading" @click="downloadAttachment">{{ downloading ? '正在下载…' : '下载附件' }}<Icon name="download" :size="14" /></button></footer>
  </dialog></Teleport>
</template>
<style scoped>
.attachment-dialog { margin: auto; padding: 0; width: min(820px, calc(100vw - 32px)); max-height: calc(100dvh - 48px); border: 1px solid var(--border-color-medium); border-radius: 16px; background: var(--bg-surface); color: var(--text-primary); box-shadow: var(--shadow-xl); }
.attachment-dialog::backdrop { background: var(--overlay-backdrop, var(--alpha-00000088)); backdrop-filter: blur(4px); }
header, footer { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 16px 20px; }header { border-bottom: 1px solid var(--border-color); }header > span { display: flex; align-items: center; gap: 10px; min-width: 0; }strong { font-size: var(--font-size-body); overflow-wrap: anywhere; }
.attachment-view { padding: 24px; max-height: calc(100dvh - 200px); overflow: auto; background: var(--bg-page); text-align: center; }.attachment-view img { max-width: 100%; max-height: 65vh; object-fit: contain; border-radius: 6px; }pre { white-space: pre-wrap; overflow-wrap: anywhere; text-align: left; font-family: inherit; font-size: var(--font-size-body); line-height: 1.9; }footer { font-size: var(--font-size-meta); color: var(--text-tertiary); border-top: 1px solid var(--border-color); }footer button { background: transparent; border: 0; padding: 5px 0; display: inline-flex; gap: 7px; align-items: center; color: var(--text-primary); text-decoration: none; }
footer small { display: block; margin-top: 5px; color: var(--color-danger); }
.load-more { border: 1px solid var(--border-color); border-radius: 8px; padding: 8px 16px; margin-top: 16px; background: var(--bg-surface); color: var(--text-primary); }
</style>
