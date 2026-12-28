<script setup lang="ts">
import { formatBytes } from '@/utils/attachmentFiles'
import { useConfirmDialog } from '@/composables/useConfirmDialog'
import { computed, onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import type { KnowledgeBase } from '@/types'
import type { DocumentHit, DocumentSearch, KnowledgeDocument, ParserCapabilities } from '@/types/documents'
import { documentApi } from '@/api/documents'
import { ApiError } from '@/api'
import { errorMessage } from '@/api/errors'
import DocumentPreview from '@/components/knowledge/DocumentPreview.vue'
import StatusRing from '@/components/ui/StatusRing.vue'
import Icon from '@/components/ui/Icon.vue'
const props = defineProps<{ kb: KnowledgeBase }>()
const emit = defineEmits<{ back: []; changed: [] }>()
const documents = ref<KnowledgeDocument[]>([])
const capabilities = ref<ParserCapabilities>()
const loading = ref(true)
const error = ref('')
const processErrors = ref(new Map<string, string>())
const uploadError = ref('')
const formatsLoading = ref(false)
const formatError = ref('')
const sizeLimit = computed(() => capabilities.value ? (capabilities.value.max_bytes / (1024 * 1024)) + ' MB' : '')
const uploading = ref('')
const busy = ref(new Set<string>())
const dragging = ref(false)
const input = ref<HTMLInputElement>()
const query = ref('')
const searching = ref(false)
const results = ref<DocumentSearch>()
const searchError = ref('')
const preview = ref<{ id: string; filename: string; page: number; version: number }>()
let listVersion = 0
let searchVersion = 0
let timer: ReturnType<typeof setTimeout> | undefined
let alive = true
const controller = new AbortController()
const activeStages = ['queued', 'parsing', 'embedding', 'saving']
const labels: Record<string, string> = { queued: '等待处理', parsing: '提取文字', embedding: '准备搜索', saving: '保存中', ready: '可搜索', failed: '处理失败', legacy: '待重新处理' }
const ready = computed(() => documents.value.filter(doc => doc.status === '已索引').length)
function invalidateSearch() {
  searchVersion++
  results.value = undefined
  searchError.value = ''
}
watch(() => query.value.trim(), invalidateSearch)
async function load(silent = false) {
  const version = ++listVersion
  clearTimeout(timer)
  if (!silent) loading.value = true
  try {
    const data = await documentApi.list(props.kb.id, controller.signal)
    if (!alive || version !== listVersion) return
    if (results.value?.chunks.some(hit => !data.items.some(doc =>
      doc.id === hit.doc_id && doc.version === hit.index_version))) invalidateSearch()
    documents.value = data.items
    error.value = ''
    if (data.items.some(doc => activeStages.includes(doc.stage))) timer = setTimeout(() => { void load(true) }, 1400)
    else if (silent) emit('changed')
  } catch (e) { if (alive && version === listVersion) error.value = e instanceof Error ? e.message : '文档列表加载失败' }
  finally { if (alive && version === listVersion) loading.value = false }
}
async function loadFormats() {
  if (formatsLoading.value) return
  formatsLoading.value = true
  formatError.value = ''
  try { capabilities.value = await documentApi.capabilities() }
  catch { formatError.value = '无法读取支持的文件格式。' }
  finally { formatsLoading.value = false }
}
async function upload(files: FileList | null) {
  dragging.value = false
  const queue = Array.from(files || [])
  // Clear even when validation fails so the same, corrected file can be picked again.
  if (input.value) input.value.value = ''
  const formats = capabilities.value
  if (!queue.length || uploading.value || !formats) return
  uploadError.value = ''
  const failures: string[] = []
  let submitted = false
  try {
    for (const [index, file] of queue.entries()) {
      if (!alive) return
      const extension = '.' + file.name.split('.').pop()?.toLowerCase()
      if (!formats.extensions.includes(extension)) {
        failures.push(file.name + ' 格式不支持')
        continue
      }
      if (!file.size || file.size > formats.max_bytes) {
        failures.push(file.name + (file.size ? ' 超过 ' + sizeLimit.value : ' 是空文件'))
        continue
      }
      uploading.value = queue.length > 1 ? `${index + 1} / ${queue.length} · ${file.name}` : file.name
      submitted = true
      try { await documentApi.upload(props.kb.id, file) }
      catch (e) { failures.push(file.name + ' · ' + (e instanceof Error ? e.message : '上传失败，请重试')) }
    }
    if (!alive) return
    uploadError.value = failures.join('\n')
    if (submitted) {
      await load()
      if (alive) emit('changed')
    }
  } finally { uploading.value = '' }
}
async function retry(doc: KnowledgeDocument) {
  if (busy.value.has(doc.id)) return
  busy.value.add(doc.id)
  processErrors.value.delete(doc.id)
  try { await documentApi.retry(props.kb.id, doc.id); if (alive) { invalidateSearch(); await load(); emit('changed') } }
  catch (e) { if (alive) processErrors.value.set(doc.id, errorMessage(e, '文档处理失败')) }
  finally { busy.value.delete(doc.id) }
}
async function askDelete(doc: KnowledgeDocument) {
  await confirmAction({
    title: '删除文档',
    description: `将从知识库删除「${doc.filename}」，保留已有引用。`,
    confirmLabel: '删除文档',
    action: async () => {
      busy.value.add(doc.id)
      try {
        await documentApi.remove(props.kb.id, doc.id)
        if (alive) {
          documents.value = documents.value.filter(item => item.id !== doc.id)
          invalidateSearch()
          await load()
          if (alive) emit('changed')
        }
      } finally { busy.value.delete(doc.id) }
    },
  })
}
async function search() {
  if (!query.value.trim() || searching.value) return
  const version = ++searchVersion
  searching.value = true
  searchError.value = ''
  try {
    const value = await documentApi.search(props.kb.id, query.value.trim())
    if (alive && version === searchVersion) results.value = value
  } catch (e) {
    if (!alive || version !== searchVersion) return
    if (e instanceof ApiError && [401, 403, 404, 409].includes(e.status)) results.value = undefined
    searchError.value = e instanceof Error ? e.message : '检索失败，请重试'
  } finally { searching.value = false }
}
function viewHit(hit: DocumentHit) { preview.value = { id: hit.doc_id, filename: hit.docnm_kwd, page: Math.floor(hit.chunk_order / 20) + 1, version: hit.index_version } }
onMounted(() => {
  void load()
  void loadFormats()
})
onActivated(() => { if (!loading.value) void load(true) })
onUnmounted(() => { alive = false; controller.abort(); clearTimeout(timer) })
const { confirmAction } = useConfirmDialog()
</script>
<template>
  <section class="page-body document-manager" aria-label="知识库文档">
    <button class="back-link" @click="emit('back')"><Icon name="arrow-left" :size="14" />所有知识库</button>
    <div class="collection-title">
      <div><h2>{{ kb.name }}</h2><p v-if="kb.description">{{ kb.description }}</p></div>
      <span>{{ ready }} / {{ documents.length }} 份可搜索</span>
    </div>
    <p v-if="!kb.enabled" class="collection-notice"><Icon name="info" :size="15" />已停用，新对话不会引用这里的文档。</p>
    <input v-if="capabilities" ref="input" class="file-input" type="file" multiple tabindex="-1"
      :accept="capabilities.extensions.join(',')" aria-label="选择上传文档" @change="upload(($event.target as HTMLInputElement).files)" />
    <button class="upload-zone" :class="{ dragging, uploading }" :disabled="!!uploading || !capabilities"
      title="扫描件请先识别文字，旧版 DOC 文档请另存为 DOCX。"
      @click="input?.click()" @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false"
      @drop.prevent="upload($event.dataTransfer?.files || null)">
      <span class="upload-mark"><StatusRing v-if="uploading" status="running" /><Icon v-else name="upload" :size="20" /></span>
      <strong>{{ uploading ? '正在上传' : dragging ? '松开上传' : '拖入文档，或点击选择' }}</strong>
      <small>
        {{ uploading || (capabilities ? capabilities.extensions.map(ext => ext.slice(1).toUpperCase()).join(' · ') + '　每份最多 ' + sizeLimit : formatError ? '暂时无法上传' : '正在读取支持的格式…') }}
      </small>
    </button>
    <p v-if="formatError" class="form-error" role="alert">{{ formatError }} <button class="text-action" @click="loadFormats">重试</button></p>
    <p v-if="uploadError" class="form-error upload-error" role="alert">{{ uploadError }}</p>
    <div class="document-heading">
      <h3>文档</h3>
      <button class="text-action" :disabled="loading" @click="load()"><Icon name="refresh" :size="14" />刷新</button>
    </div>
    <p v-if="error" class="form-error" role="alert">{{ error }} <button class="text-action" @click="load()">重试</button></p>
    <div v-if="loading && !documents.length" class="document-empty" role="status"><StatusRing status="running" />正在读取文档…</div>
    <p v-else-if="!documents.length && !error" class="document-empty">还没有文档</p>
    <div v-else class="document-list">
      <article v-for="doc in documents" :key="doc.id" class="document-row">
        <span class="document-mark"><Icon name="proposal" :size="20" /></span>
        <div class="document-info">
          <h4>{{ doc.filename }}</h4>
          <p :title="doc.embedding.method">
            {{ formatBytes(doc.file_size) }}
            <span v-if="doc.metadata.page_count"> · {{ doc.metadata.page_count }} 页</span>
            <span v-if="doc.chunk_count"> · {{ doc.chunk_count }} 个片段</span>
          </p>
          <p v-if="processErrors.has(doc.id)" class="document-error" role="alert">{{ processErrors.get(doc.id) }}</p>
          <p v-else-if="doc.error" class="document-error">{{ doc.error }}</p>
          <p v-else-if="doc.embedding.status === 'failed'" class="document-warning" :title="doc.embedding.error">语义搜索暂不可用，仍可按关键词查找。</p>
          <p v-if="doc.metadata.blank_pages?.length" class="document-warning">{{ doc.metadata.blank_pages.length }} 页未读到文字，扫描件请先识别文字。</p>
        </div>
        <div class="document-state">
          <StatusRing :status="doc.stage" /><span>{{ labels[doc.stage] || doc.status }}</span>
        </div>
        <div class="document-actions">
          <button v-if="doc.chunk_count && doc.status === '已索引'" class="text-action"
            @click="preview = { id: doc.id, filename: doc.filename, page: 1, version: doc.version }">查看原文</button>
          <button v-if="doc.can_retry" class="text-action" title="重新读取文档，更新搜索内容" :disabled="busy.has(doc.id)" @click="retry(doc)">
            {{ processErrors.has(doc.id) || doc.stage === 'failed' || doc.embedding.status === 'failed' ? '重试' : '重新处理' }}
          </button>
          <button class="document-delete" title="删除文档" :aria-label="'删除文档 ' + doc.filename" :disabled="busy.has(doc.id)"
            @click="askDelete(doc)"><Icon name="trash" :size="16" /></button>
        </div>
      </article>
    </div>
    <section v-if="ready || query || searching" class="retrieval-test" aria-label="搜索文档" :aria-busy="searching">
      <h3 title="只查找原文，不调用对话模型。">搜索文档</h3>
      <form @submit.prevent="search">
        <label class="settings-search"><Icon name="search" :size="15" />
          <input v-model="query" type="search" placeholder="输入问题或关键词" aria-label="文档检索问题" maxlength="4000" />
        </label>
        <button class="submit-btn" :disabled="searching || !query.trim() || !ready">{{ searching ? '搜索中…' : '搜索' }}</button>
      </form>
      <p v-if="searchError" class="form-error" role="alert">{{ searchError }}</p>
      <p v-for="warning in results?.warnings" :key="warning" class="document-warning">{{ warning }}</p>
      <div v-if="results" class="retrieval-results">
        <p class="result-summary" role="status" :title="results.method === 'hybrid' ? '语义和关键词搜索' : '关键词搜索'">
          {{ results.total ? `找到 ${results.total} 个片段` : '没有找到相关内容，试试其他关键词。' }}
          <span v-if="results.rerank?.status === 'applied'"> · 已按相关性排序</span>
        </p>
        <article v-for="hit in results.chunks" :key="hit.chunk_id">
          <button class="result-title" @click="viewHit(hit)">
            <Icon name="proposal" :size="15" /><strong>{{ hit.docnm_kwd }}</strong><Icon name="arrow-up-right" :size="13" />
          </button>
          <small>{{ hit.position.page ? `第 ${hit.position.page} 页` : hit.position.section || '正文' }} · 片段 {{ hit.chunk_order + 1 }}</small>
          <p>{{ hit.content_with_weight }}</p>
        </article>
      </div>
    </section>
    <DocumentPreview v-if="preview" :key="preview.id" :kb-id="kb.id" :doc-id="preview.id" :filename="preview.filename"
      :initial-page="preview.page" :version="preview.version" @close="preview = undefined" />
  </section>
</template>
<style scoped>
.back-link, .text-action { display: inline-flex; align-items: center; gap: 6px; background: none; border: 0; padding: 4px 0; color: var(--text-tertiary); font-size: var(--font-size-meta); }
.back-link:hover, .text-action:hover { color: var(--text-primary); }
.collection-title { display: flex; gap: 20px; justify-content: space-between; align-items: center; margin: 18px 0; }
.collection-title h2 { font-size: 1.3125rem; font-weight: 550; letter-spacing: -.5px; overflow-wrap: anywhere; }
.collection-title p { color: var(--text-tertiary); font-size: var(--font-size-ui); margin-top: 10px; line-height: 1.8; }
.collection-title > span { white-space: nowrap; font-size: var(--font-size-meta); color: var(--text-tertiary); }
.file-input { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; }
.upload-zone { display: flex; flex-direction: column; align-items: center; justify-content: center; width: 100%; padding: 18px 20px; gap: 8px; border: 1px dashed var(--gray-200); background: var(--gray-0); border-radius: 12px; color: var(--text-secondary); transition: background 160ms, border-color 160ms; }
.upload-zone:hover, .upload-zone.dragging { background: var(--gray-100); border-color: var(--gray-400); }
.upload-zone strong { font-size: var(--font-size-body); font-weight: 500; }
.upload-error { overflow-wrap: anywhere; white-space: pre-line; max-height: 160px; overflow: auto; }
.upload-zone small { font-size: var(--font-size-meta); color: var(--text-tertiary); line-height: 1.6; max-width: 100%; overflow-wrap: anywhere; }
.upload-mark { width: 42px; height: 44px; background: var(--gray-0); border: 1px solid var(--gray-200); box-shadow: 0 2px 3px var(--alpha-00000004); border-radius: 9px; display: grid; place-items: center; margin-bottom: 3px; }
.upload-note { font-size: var(--font-size-caption); line-height: 1.8; color: var(--text-tertiary); margin-top: 12px; }
.collection-notice { display: flex; gap: 8px; align-items: center; font-size: var(--font-size-ui); color: var(--text-tertiary); margin-bottom: 18px; }
h3 { font-size: var(--font-size-body); font-weight: 550; }
.document-heading { display: flex; align-items: center; justify-content: space-between; margin: 30px 0 12px; }
.document-list { border-top: 1px solid var(--border-color-light); }
.document-row { display: grid; grid-template-columns: 32px minmax(0,1fr) auto; gap: 12px; align-items: start; padding: 16px 0; border-bottom: 1px solid var(--border-color-light); }
.document-mark { color: var(--text-tertiary); padding-top: 2px; }
.document-info { overflow-wrap: anywhere; }
.document-info h4 { font-size: var(--font-size-ui); font-weight: 500; overflow-wrap: anywhere; }
.document-info p { font-size: var(--font-size-caption); color: var(--text-tertiary); margin-top: 6px; line-height: 1.7; }
.document-state { display: flex; align-items: center; gap: 6px; font-size: var(--font-size-caption); color: var(--text-tertiary); }
.document-actions { grid-column: 2 / -1; display: flex; flex-wrap: wrap; gap: 4px 16px; align-items: center; }
.document-delete { border: 0; background: none; color: var(--text-tertiary); padding: 4px; margin-left: auto; }
.document-delete:hover { color: var(--color-danger); }
.document-error, .document-info .document-error { color: var(--color-danger); }
.document-warning, .document-info .document-warning { color: var(--tint-8a693b); font-size: var(--font-size-meta); line-height: 1.8; }
.document-empty { display: flex; align-items: center; gap: 10px; padding: 32px 0; color: var(--text-tertiary); font-size: var(--font-size-ui); }
.retrieval-test { margin-top: 36px; padding-top: 26px; border-top: 1px solid var(--border-color); }
.retrieval-test > p:not(.form-error, .document-warning) { font-size: var(--font-size-meta); color: var(--text-tertiary); line-height: 1.8; margin-top: 8px; }
.retrieval-test form { display: flex; gap: 10px; margin: 18px 0; }
.retrieval-test .settings-search { margin: 0; flex: 1; min-width: 0; max-width: 580px; }
.retrieval-test .submit-btn { flex-shrink: 0; }
.result-summary { color: var(--text-tertiary); font-size: var(--font-size-meta); margin: 20px 0; }
.retrieval-results article { padding: 18px 0; border-top: 1px solid var(--border-color-light); }
.result-title { display: flex; gap: 8px; align-items: center; border: 0; background: none; color: var(--text-secondary); text-align: left; padding: 0; font-size: var(--font-size-ui); }
.result-title strong { font-weight: 500; overflow-wrap: anywhere; }
.retrieval-results small { display: block; color: var(--text-tertiary); font-size: var(--font-size-caption); margin: 8px 0; }
.retrieval-results article > p { font-size: var(--font-size-ui); line-height: 1.85; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 200px; overflow: auto; }
.document-row-enter-active, .document-row-leave-active { transition: opacity 160ms, transform 160ms; }
.document-row-enter-from, .document-row-leave-to { opacity: 0; transform: translateY(5px); }
@media(max-width:600px) { .collection-title { flex-direction: column; align-items: flex-start; gap: 10px; }
.upload-zone { padding: 16px 12px; }
.upload-zone > span { line-height: 1.8; }
.document-row { grid-template-columns: 24px minmax(0,1fr); }
.document-state { grid-column: 2; }
.document-actions { gap: 16px; }
.retrieval-test { margin-top: 28px; } }
@media(prefers-reduced-motion:reduce) { .upload-zone { transition: none; } }
</style>
