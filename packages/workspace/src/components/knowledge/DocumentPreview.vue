<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import { ApiError } from '@/api'
import { documentApi } from '@/api/documents'
import type { DocumentChunk } from '@/types/documents'
import Icon from '@/components/ui/Icon.vue'
const props = defineProps<{ kbId: string; docId: string; filename: string; initialPage?: number; version?: number }>()
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement>()
const content = ref<HTMLElement>()
const chunks = ref<DocumentChunk[]>([])
const page = ref(props.initialPage || 1)
const requestedPage = ref(page.value)
const total = ref(0)
const busy = ref(false)
const error = ref('')
async function load(target = requestedPage.value) {
  if (busy.value) return
  busy.value = true
  requestedPage.value = target
  error.value = ''
  try {
    const result = await documentApi.chunks(props.kbId, props.docId, target, props.version)
    chunks.value = result.items
    total.value = result.total
    page.value = target
    await nextTick()
    content.value?.scrollTo(0, 0)
  } catch (e) {
    // Keep the last readable page on transient errors, never after removal or reindexing.
    if (e instanceof ApiError && [401, 403, 404, 409].includes(e.status)) chunks.value = []
    error.value = e instanceof Error ? e.message : '原文加载失败'
  } finally { busy.value = false }
}
onMounted(() => { dialog.value?.showModal(); void load() })
</script>
<template>
  <dialog ref="dialog" class="document-preview" :aria-label="`文档原文：${filename}`" @close="emit('close')" @click="event => { if (event.target === dialog) dialog?.close() }">
    <header><div><span class="eyebrow">文档原文</span><h2>{{ filename }}</h2><p>按页码或章节保留的原文片段</p></div><button class="preview-close" aria-label="关闭原文" @click="dialog?.close()"><Icon name="x" :size="18" /></button></header>
    <p v-if="error" class="form-error preview-error" role="alert">{{ error }} <button class="text-button" @click="load()">重试</button></p>
    <div ref="content" class="preview-content" :aria-busy="busy">
      <p v-if="!chunks.length && !busy && !error" class="preview-empty">没有可预览的片段，请查看文档处理状态。</p>
      <article v-for="chunk in chunks" :key="chunk.id"><div class="chunk-location"><span>{{ chunk.position.page ? `第 ${chunk.position.page} 页` : chunk.position.section || '正文' }}</span><span>片段 {{ chunk.order + 1 }} · v{{ chunk.position.index_version || 0 }}</span></div><p>{{ chunk.content }}</p></article>
    </div>
    <footer>
      <span role="status">{{ busy ? '正在读取原文…' : total + ' 个片段' }}</span>
      <div>
        <button class="cancel-btn" :disabled="page <= 1 || busy" @click="load(page - 1)">上一页</button>
        <span>{{ page }} / {{ Math.max(page, Math.ceil(total / 20)) }}</span>
        <button class="cancel-btn" :disabled="page * 20 >= total || busy" @click="load(page + 1)">下一页</button>
      </div>
    </footer>
  </dialog>
</template>
<style scoped>
.preview-content { flex: 1; }
.preview-error { padding-inline: 24px; }
footer > div { white-space: nowrap; }
.document-preview { width: min(760px, calc(100vw - 32px)); height: min(86dvh, 820px); margin: auto; border: 1px solid var(--gray-200); border-radius: 14px; padding: 0; background: var(--bg-surface); box-shadow: 0 18px 70px var(--alpha-00000022); color: var(--text-primary); }
.document-preview[open] { display: flex; flex-direction: column; }
.document-preview::backdrop { background: var(--alpha-17171755); }
header { padding: 24px; display: flex; gap: 16px; justify-content: space-between; border-bottom: 1px solid var(--border-color-light); } header > div { min-width: 0; } h2 { font-size: var(--font-size-section); font-weight: 550; overflow-wrap: anywhere; margin-top: 5px; }.eyebrow { font-size: var(--font-size-caption); color: var(--text-tertiary); } header p { font-size: var(--font-size-meta); color: var(--text-tertiary); margin-top: 8px; }.preview-close { border: 0; background: var(--gray-50); height: 30px; width: 30px; border-radius: 7px; flex-shrink: 0; }.preview-content { overflow: auto; padding: 0 24px; min-height: 120px; }.preview-content article { padding: 22px 0; border-bottom: 1px solid var(--border-color-light); }.chunk-location { display: flex; justify-content: space-between; gap: 12px; color: var(--text-tertiary); font-size: var(--font-size-caption); }.preview-content article > p { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.9; font-size: var(--font-size-body); margin-top: 12px; }.preview-empty { padding: 32px 0; font-size: var(--font-size-ui); color: var(--text-tertiary); } footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 16px 24px; border-top: 1px solid var(--border-color-light); font-size: var(--font-size-meta); color: var(--text-tertiary); } footer > div { display: flex; align-items: center; gap: 12px; }.text-button { border: 0; background: none; text-decoration: underline; }
@media(max-width:600px) { header { padding: 20px; } .preview-content { padding: 0 20px; } footer { padding: 16px; } }
@media(max-width:389px) {
  footer { flex-direction: column; gap: 8px; padding-block: 10px; }
  footer > div { width: 100%; justify-content: space-between; gap: 4px; }
}
@media(max-height:480px) {
  .document-preview { height: calc(100dvh - 32px); }
  header, footer { padding: 10px 16px; }
  header p, .eyebrow { display: none; }
  .preview-content { min-height: 0; }
}
</style>
