<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useResearch } from '@/composables/useResearch'
import { useMessageIdentity } from '@/composables/useMessageIdentity'
import { searchChannelName } from '@/utils/searchChannels'
import type { SearchTrace } from '@/types'
import Icon from '@/components/ui/Icon.vue'
import RunContextSummary from '@/components/discussion/RunContextSummary.vue'
import StatusRing from '@/components/ui/StatusRing.vue'
import SourceList from '@/components/research/SourceList.vue'
import RunUsagePanel from '@/components/discussion/RunUsagePanel.vue'

const props = defineProps<{ round: number }>()
const { runByRound, searchesByRun, sourceIndex, statuses } = useResearch()
const { identity } = useMessageIdentity()
const run = computed(() => runByRound.value.get(props.round))
const traces = computed(() => searchesByRun.value.get(run.value?.id || '') || [])
const runSources = computed(() => [...(sourceIndex.value.get(run.value?.id || '')?.values() || [])])
const evidence = computed(() => runSources.value.filter(item => item.kind === 'web'))
const documents = computed(() => runSources.value.filter(item => item.kind === 'document'))
const live = computed(() => !!run.value && ['queued', 'running', 'cancelling'].includes(run.value.status))
const planning = computed(() => live.value ? Object.values(statuses.value).filter(item =>
  item.run_id === run.value?.id && item.status === 'planning' && !traces.value.some(trace => trace.model_id === item.model_id)) : [])
const queries = computed(() => {
  const groups = new Map<string, SearchTrace[]>()
  for (const trace of traces.value) {
    const key = JSON.stringify([trace.model_id, trace.phase, trace.query])
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(trace)
  }
  return [...groups.values()].map(attempts => ({
    attempts,
    trace: attempts.find(item => item.status === 'complete') || attempts.at(-1)!,
  }))
})
const searching = computed(() => live.value && (planning.value.length > 0 || traces.value.some(item => item.status === 'searching')))
const switched = computed(() => queries.value.reduce((sum, item) =>
  sum + Math.max(item.attempts.filter(attempt => attempt.provider !== 'none').length - 1, 0), 0))
const deepseek = computed(() => traces.value.some(trace => trace.provider === 'deepseek' && trace.status === 'complete'))
const researchStatus = computed(() => {
  if (searching.value) return 'running'
  if (queries.value.some(item => item.trace.status === 'failed')) return evidence.value.length ? 'partial' : 'failed'
  return evidence.value.length ? 'complete' : live.value ? 'pending' : 'empty'
})
const expanded = ref(false)
const manuallyToggled = ref(false)
watch(searching, value => { if (!manuallyToggled.value) expanded.value = value }, { immediate: true })
function toggleResearch() {
  expanded.value = !expanded.value
  manuallyToggled.value = true
}
const searchSources = computed(() => {
  const index = new Map<string, typeof evidence.value>()
  for (const source of evidence.value) {
    const key = source.search_id || ''
    if (!index.has(key)) index.set(key, [])
    index.get(key)!.push(source)
  }
  return index
})
const followUpClaims = computed(() => new Set([
  ...(run.value?.stats.deliberation?.unanswered_claim_ids || []),
  ...(run.value?.stats.deliberation?.pending_verification_claim_ids || []),
]).size)
const labels: Record<string, string> = { searching: '正在搜索', complete: '已完成', empty: '无可用结果', failed: '检索失败', cancelled: '已停止', interrupted: '已中断', planning: '拟定检索词' }
const terminalLabels: Record<string, string> = { failed: '本轮未完成', partial: '部分完成', cancelled: '已停止', interrupted: '服务重启，本轮已中断' }
function modelName(id: string) { return identity(id, run.value?.id).name }
</script>
<template>
  <div v-if="run" class="research-panel" :class="{ settled: run.status === 'done' || run.mode === 'single' }">
    <RunContextSummary :run="run" />
    <RunUsagePanel :run="run" />
    <p v-if="followUpClaims" class="run-notice" role="status"><Icon name="info" :size="15" /><span>仍有 {{ followUpClaims }} 项质疑待跟进。{{ run.stats.deliberation?.budget_skipped_claim_ids.length ? '本轮回应次数已用完。' : '' }}</span></p>
    <div v-if="run.context_snapshot.knowledge_base_ids?.length" class="document-research">
      <p v-if="documents.length" class="research-explainer" title="各模型的实际引用显示在对应回答下方。">
        {{ run.context_snapshot.document_retrieval?.method === 'hybrid' ? '关键词与向量检索' : '关键词检索' }}{{ run.context_snapshot.document_retrieval?.rerank?.status === 'applied' ? ' · 已重排' : '' }} · 命中 {{ documents.length }} 个文档片段
      </p>
      <p v-else class="research-explainer">所选知识库中未找到相关片段。</p>
      <SourceList :sources="documents" label="条文档资料" />
      <p v-for="warning in run.context_snapshot.document_retrieval?.warnings" :key="warning" class="research-explainer retrieval-warning">{{ warning }}</p>
    </div>
    <p v-if="terminalLabels[run.status]" class="run-notice" role="status"><Icon name="info" :size="15" /><span>{{ terminalLabels[run.status] }}{{ run.error && run.error !== terminalLabels[run.status] ? ` · ${run.error}` : '' }}</span></p>
    <details v-if="run.options.web_search" :open="expanded" class="research-details">
      <summary @click.prevent="toggleResearch"><StatusRing :status="researchStatus" /><strong>独立联网研究</strong>
        <span>{{ queries.length }} 次检索 · {{ evidence.length }} 条资料{{ switched ? ' · 已切换 ' + switched + ' 次' : '' }}{{ deepseek ? ' · 使用 DeepSeek 备用搜索' : '' }}</span>
        <Icon name="chevron-down" :size="14" />
      </summary>
      <div v-if="expanded" class="research-timeline">
        <div v-for="item in planning" :key="item.model_id" class="search-step"><StatusRing :status="item.status" /><strong>{{ modelName(item.model_id) }}</strong><span>{{ labels[item.status] }}</span></div>
        <div v-for="{ trace, attempts } in queries" :key="attempts[0]!.id" class="search-step" :class="{ failed: trace.status === 'failed' }">
          <StatusRing :status="trace.status" /><strong>{{ modelName(trace.model_id) }}</strong><span>{{ labels[trace.status] || trace.status }}</span>
          <p class="search-query">{{ trace.query }}</p>
          <p v-for="attempt in attempts" :key="attempt.id" class="channel-attempt" :class="{ 'search-error': attempt.error && trace.status === 'failed' }">
            {{ searchChannelName(attempt.provider) }}{{ attempt.provider === 'deepseek' ? ' 备用搜索' : '' }} · {{ attempt.error || labels[attempt.status] }}
            <template v-if="attempt.elapsed_ms != null"> · {{ (attempt.elapsed_ms / 1000).toFixed(1) }} 秒</template>
          </p>
          <SourceList class="search-result-links" :sources="searchSources.get(trace.id) || []" label="条检索资料" />
        </div>
        <p v-if="!traces.length && !planning.length" class="research-explainer">{{ live ? '准备检索…' : '本轮未取得搜索记录。' }}</p>
      </div>
    </details>
  </div>
</template>
<style scoped>
.research-panel { margin: 18px 0 24px; font-size: var(--font-size-ui); }
.research-panel.settled { display: flex; align-items: center; flex-wrap: wrap; gap: 5px 20px; margin: 10px 0 12px; }
.settled > :deep(details) { min-width: 0; max-width: 100%; margin: 0; }
.settled > :deep(details:not([open])) { border-color: transparent; }
.settled > :deep(details:not([open]) > summary) { padding: 7px 0; }
.settled > :deep(details[open]), .settled > :deep(.memory-status), .settled > .run-notice { flex-basis: 100%; }
.settled > .run-notice { order: -1; padding: 5px 0; }
.settled > .document-research { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; margin: 0; min-width: 0; }
.settled > .document-research :deep(.source-list), .settled > .document-research p { margin: 0; }
.settled > .document-research:has(.source-rows), .settled > .document-research:has(.source-rows) :deep(.source-list),
.settled > .document-research .retrieval-warning { flex-basis: 100%; }
.document-research { margin-bottom: 14px; }
.run-notice { display: flex; gap: 8px; padding: 12px 0; color: var(--tint-876636); line-height: 1.7; }
.run-notice .ui-icon { flex-shrink: 0; margin-top: 3px; }
.research-details { border: 1px solid var(--border-color); border-radius: 10px; }
summary { display: flex; gap: 9px; align-items: center; list-style: none; cursor: pointer; padding: 13px 15px; color: var(--text-secondary); }
summary::-webkit-details-marker { display: none; }
summary strong { font-size: var(--font-size-ui); font-weight: 500; }
summary > span:not(.status-ring) { font-size: var(--font-size-meta); color: var(--text-tertiary); margin-left: auto; }
.research-timeline { padding: 0 16px 16px; }
.research-explainer { color: var(--text-tertiary); font-size: var(--font-size-meta); line-height: 1.8; margin-bottom: 8px; }
.search-step { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 14px 0 5px; border-top: 1px solid var(--border-color-light); margin-top: 12px; }
.search-step strong { font-weight: 500; }
.search-step > span:not(.status-ring) { margin-left: auto; color: var(--text-tertiary); font-size: var(--font-size-meta); }
.search-step p { flex-basis: 100%; line-height: 1.7; overflow-wrap: anywhere; }
.search-query { color: var(--text-secondary); }
.channel-attempt { color: var(--text-tertiary); font-size: var(--font-size-meta); }
.search-error { color: var(--color-danger); }
.search-result-links { flex-basis: 100%; min-width: 0; margin-top: 0; }
.search-result-links a { color: var(--text-secondary); font-size: var(--font-size-meta); overflow-wrap: anywhere; text-underline-offset: 3px; }
@media(max-width: 767px) { summary { flex-wrap: wrap; } summary > span:not(.status-ring) { margin-left: 0; } }
</style>
