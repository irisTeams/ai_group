import { computed, ref, shallowRef } from 'vue'
import { api } from '@/api'
import { serviceMessage } from '@/api/errors'
import type { EvidenceSource, ResearchRun, ResearchSnapshot, RunUsageSummary, SearchTrace } from '@/types'
import type { StreamEvent } from '@/utils/streamEvents'

const webSearch = ref(false)
const runs = ref<ResearchRun[]>([])
const searches = ref<SearchTrace[]>([])
const runById = computed(() => new Map(runs.value.map(run => [run.id, run])))
const runByRound = computed(() => new Map(runs.value.map(run => [run.round, run])))
const searchesByRun = computed(() => {
  const grouped = new Map<string, SearchTrace[]>()
  for (const trace of searches.value) {
    if (!grouped.has(trace.run_id)) grouped.set(trace.run_id, [])
    grouped.get(trace.run_id)!.push(trace)
  }
  return grouped
})
// Evidence is immutable. One replacement per packet avoids proxying thousands
// of historical locators and invalidating readers for every individual row.
const sources = shallowRef<EvidenceSource[]>([])
// One lookup per snapshot/update instead of scanning all historical evidence
// separately for every citation in every mounted answer.
const sourceIndex = computed(() => {
  const index = new Map<string, Map<string, EvidenceSource>>()
  for (const source of sources.value) {
    if (!index.has(source.run_id)) index.set(source.run_id, new Map())
    index.get(source.run_id)!.set(source.id, source)
  }
  return index
})
const statuses = ref<Record<string, { model_id: string; run_id: string; status: string; error?: string }>>({})
const error = ref('')

function resetResearch() {
  runs.value = []
  searches.value = []
  sources.value = []
  statuses.value = {}
  error.value = ''
}
function applyResearch(snapshot: ResearchSnapshot) {
  error.value = ''
  for (const run of snapshot.runs) {
    if (run.error) run.error = serviceMessage(run.error, '本轮未完成，请查看各模型的状态')
    if (run.stats.memory_error) run.stats.memory_error = serviceMessage(run.stats.memory_error, '暂时无法整理记忆')
    const stats = runById.value.get(run.id)?.stats
    const current = stats?.usage
    if (current && (current.revision ?? -1) > (run.stats.usage?.revision ?? -1)) run.stats.usage = current
    const reading = stats?.reading
    if (reading && reading.revision > (run.stats.reading?.revision ?? -1)) run.stats.reading = reading
  }
  for (const trace of snapshot.searches) {
    if (trace.error) trace.error = serviceMessage(trace.error, '检索未完成，请检查搜索设置')
  }
  runs.value = snapshot.runs
  searches.value = snapshot.searches
  sources.value = snapshot.sources
}
function mergePage(page: ResearchSnapshot, before?: number) {
  // Keep previously opened rounds on a terminal refresh. With a cursor we
  // replace only the newer suffix; an earlier page never replaces live data.
  const retained = before === undefined ? runs.value : runs.value.filter(item => item.round < before)
  const ids = new Set(retained.map(item => item.id))
  const older = {
    runs: retained,
    searches: searches.value.filter(item => ids.has(item.run_id)),
    sources: sources.value.filter(item => ids.has(item.run_id)),
  }
  const [left, right]: [ResearchSnapshot, ResearchSnapshot] = before === undefined ? [page, older] : [older, page]
  applyResearch({ runs: [...left.runs, ...right.runs], searches: [...left.searches, ...right.searches],
    sources: [...left.sources, ...right.sources] })
}

function recordRun(id: string, round: number, mode: 'single' | 'discussion', enabled: boolean) {
  if (runs.value.some(run => run.id === id)) return
  runs.value.push({ id, round, mode, status: 'running', options: { web_search: enabled },
    context_snapshot: {}, stats: {}, created_at: new Date().toISOString() })
}
function updateUsage(runId: string, usage: RunUsageSummary) {
  const run = runById.value.get(runId)
  if (!run || (usage.revision ?? -1) < (run.stats.usage?.revision ?? -1)) return
  run.stats = { ...run.stats, usage }
}
function handleResearchEvent(data: StreamEvent) {
  if (data.type === 'file_progress') {
    const run = runById.value.get(data.run_id)
    if (run && ['queued', 'running'].includes(run.status) && data.progress.revision > (run.stats.reading?.revision ?? -1)) {
      run.stats = { ...run.stats, reading: data.progress }
    }
    return true
  }
  if (data.type === 'usage') {
    updateUsage(data.run_id, data.usage)
    return true
  }
  if (data.type === 'context' || data.type === 'memory_status') {
    const run = runById.value.get(data.run_id)
    if (run && data.type === 'context') {
      run.context_snapshot = data.context_snapshot
      if (data.configuration && Array.isArray(data.configuration.models)) run.options.configuration = data.configuration
    }
    if (run && data.type === 'memory_status') run.stats = { ...run.stats, memory_extraction: data.status, memory_saved: data.count,
      memory_error: data.error && serviceMessage(data.error, '暂时无法整理记忆') }
    return true
  }
  if (data.type === 'search' && data.search) {
    if (data.search.error) data.search.error = serviceMessage(data.search.error, '检索未完成，请检查搜索设置')
    const index = searches.value.findIndex(item => item.id === data.search.id)
    if (index < 0) searches.value.push(data.search)
    else searches.value[index] = data.search
    return true
  }
  if (data.type === 'sources') {
    const known = sourceIndex.value.get(data.run_id)
    const batch = new Set<string>()
    const additions: EvidenceSource[] = []
    for (const source of data.sources || []) {
      if (known?.has(source.id) || batch.has(source.id)) continue
      batch.add(source.id)
      additions.push(source)
    }
    if (additions.length) sources.value = [...sources.value, ...additions]
    return true
  }
  if (data.type === 'research_status') {
    statuses.value[`${data.run_id}:${data.model_id}`] = {
      run_id: data.run_id, model_id: data.model_id, status: data.status,
      error: data.error && serviceMessage(data.error, '检索未完成，请检查搜索设置'),
    }
    return true
  }
  if ((data.type === 'done' || data.type === 'cancel' || data.type === 'error') && !('msg_id' in data)) {
    const run = runById.value.get(data.run_id)
    if (run) { run.status = data.status; run.error = data.error && serviceMessage(data.error, '本轮未完成，请查看各模型的状态') }
  }
  return false
}
export function useResearch() {
  return { webSearch, runs, runById, runByRound, searches, searchesByRun, sources, sourceIndex, statuses, error, resetResearch, applyResearch, mergePage, recordRun, updateUsage, handleResearchEvent,
    fetchResearch: api.getResearchSnapshot }
}
