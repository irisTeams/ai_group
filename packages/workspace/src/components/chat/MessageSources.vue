<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Message } from '@/types'
import { useResearch } from '@/composables/useResearch'
import { useProjects } from '@/composables/useProjects'
import { useUiState } from '@/composables/useUiState'
import { useDiscussionStream } from '@/composables/useDiscussionStream'
import InputDetails from '@/components/chat/InputDetails.vue'
import SourceList from '@/components/research/SourceList.vue'
import { copyWithSources, messageCitations, type CitationSource } from '@/utils/evidence'
import { useToast } from '@/composables/useToast'
const props = defineProps<{ message?: Message }>()
const { sourceIndex } = useResearch()
const { context, recordDraft, viewScope } = useProjects()
const { setSidebarTab } = useUiState()
const { showToast } = useToast()
const showDetails = ref(false)
watch(() => props.message?.id, () => { showDetails.value = false })
const input = computed(() => props.message?.metadata?.context)
const detailLabel = computed(() => {
  const stats = input.value
  if (!stats) return ''
  if (stats.summarized_history_rounds?.length || stats.compressed_history_messages) return '对话已压缩'
  if (stats.omitted_history_messages || stats.omitted_history_images || stats.omitted_history_documents || stats.compressed_discussion_sections) return '查看输入范围'
  return ''
})
const citations = computed<CitationSource[]>(previous => messageCitations(props.message, sourceIndex.value, previous))
const evidenceSelection = computed(() => {
  const message = props.message, context = message?.metadata?.context
  const omitted = context?.omitted_source_ids || [], shortened = context?.truncated_source_ids || []
  if (!omitted.length && !shortened.length) return null
  const index = sourceIndex.value.get(message?.metadata?.run_id || '')
  const counts = new Map<string, number>()
  const names = { web: '网页检索结果', document: '知识库片段', memory: '记忆资料', history: '历史记录' }
  for (const id of omitted) {
    const kind = index?.get(id)?.kind
    const label = kind ? names[kind] : '检索资料'
    counts.set(label, (counts.get(label) || 0) + 1)
  }
  return { included: message?.metadata?.source_ids?.length || Object.keys(context?.source_visible_chars || {}).length,
    omitted: [...counts].map(([label, count]) => `${count} 条${label}`).join('、'), shortened: shortened.length }
})
function saveAs(kind: 'memory' | 'decision') {
  if (!props.message) return
  viewScope.value = context.value.project_id || 'personal'
  recordDraft.value = { kind, message: props.message }
  setSidebarTab('projects')
}
async function copyAnswer() {
  if (!props.message) return
  try {
    await navigator.clipboard.writeText(copyWithSources(props.message.content, citations.value))
    showToast('已复制回答及引用来源', 'success')
  } catch { showToast('复制失败，请检查剪贴板权限', 'error') }
}
async function original(sessionId: unknown) { if (typeof sessionId === 'string') await useDiscussionStream().switchSession(sessionId) }
</script>
<template>
  <p v-if="message?.metadata?.unverified_citations?.length" class="message-status">有来源编号未能匹配，相关结论仍需核实。</p>
  <SourceList :sources="citations" label="条引用来源" @history="original" />
  <details v-if="message?.metadata?.context?.attachments?.length" class="attachment-reading">
    <summary>文件阅读 · {{ message.metadata.context.attachments.length }} 个附件</summary>
    <ul>
      <li v-for="file in message.metadata.context.attachments" :key="file.id">
        <strong>{{ file.name }}</strong>
        <span v-if="file.mode === 'full'">{{ file.coverage === 'partial' ? '已提供可读正文，部分图文未识别' : '全文已提供' }}</span>
        <span v-else-if="file.mode === 'traversal'">分段通读 {{ file.read_parts }}/{{ file.total_parts }} · 本回答依据阅读记录</span>
        <span v-else>检索摘录 {{ file.read_parts }}/{{ file.total_parts }} · {{ file.method }}</span>
        <small v-if="file.shared">资料由 {{ file.reader_model }} 统一整理，各模型独立分析。</small>
        <small v-for="warning in file.warnings" :key="warning">{{ warning }}</small>
      </li>
    </ul>
  </details>
  <details v-if="evidenceSelection" class="evidence-selection">
    <summary>参考资料 · 使用 {{ evidenceSelection.included }} 条</summary>
    <p v-if="evidenceSelection.omitted">{{ evidenceSelection.omitted }}未发送给模型。</p>
    <p v-if="evidenceSelection.shortened">{{ evidenceSelection.shortened }} 条资料仅提供了节选。</p>
  </details>
  <InputDetails v-if="showDetails && input" :input="input" @close="showDetails = false" />
  <div v-if="message?.content && (!message.metadata?.status || message.metadata.status === 'complete')" class="save-record-actions">
    <button v-if="detailLabel" type="button" class="input-details-trigger" aria-haspopup="dialog" @click="showDetails = true">{{ detailLabel }}</button>
    <button v-if="citations.length" type="button" @click="copyAnswer">复制回答与来源</button>
    <button type="button" @click="saveAs('memory')">添加到记忆</button>
    <button v-if="context.project_id" type="button" @click="saveAs('decision')">记录我的决策</button>
  </div>
</template>
<style scoped>
.message-sources { margin: 14px 0; font-size: var(--font-size-ui); color: var(--text-secondary); }
.attachment-reading { margin: 12px 0; font-size: var(--font-size-ui); color: var(--text-secondary); }
.evidence-selection { margin: 12px 0; font-size: var(--font-size-ui); color: var(--text-secondary); }
.attachment-reading ul { list-style: none; padding: 0 12px; border-left: 2px solid var(--border-color); }
.attachment-reading li { padding: 8px 0; }
.attachment-reading span { display: block; margin-top: 5px; color: var(--text-tertiary); }
summary { cursor: pointer; padding: 7px 0; }
ol { padding-left: 20px; }
li { padding: 10px 0; overflow-wrap: anywhere; }
a { color: var(--text-secondary); text-underline-offset: 3px; }
p { margin-top: 7px; font-size: var(--font-size-meta); line-height: 1.8; max-height: 170px; overflow: auto; white-space: pre-wrap; }
small { display: block; margin-top: 7px; font-size: var(--font-size-caption); color: var(--text-tertiary); }
.message-status { color: var(--tint-876636); padding: 9px 0; font-size: var(--font-size-ui); }
.save-record-actions { display: flex; flex-wrap: wrap; gap: 6px 16px; margin: 12px 0 6px; }
.save-record-actions button, .source-action { border: 0; background: transparent; font-size: var(--font-size-ui); padding: 3px 0; color: var(--text-tertiary); }
.save-record-actions button:hover, .source-action:hover { color: var(--text-primary); text-decoration: underline; }
strong { font-weight: 550; }
</style>
