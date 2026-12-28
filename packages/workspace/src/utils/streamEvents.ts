import type { EvidenceSource, Message, PhaseType, ResearchRun, RunUsageSummary, SearchTrace } from '@/types'
import type { ProjectSnapshot } from '@/types/projects'
import type { FileReadingProgress } from '@/types/attachments'

type Envelope = { session_id: string; run_id: string; sequence?: number; event_id?: string }
type TerminalStatus = 'done' | 'partial' | 'failed' | 'cancelled' | 'interrupted'
export type StreamEvent = { type: 'heartbeat' | 'resync' } | (Envelope & (
  | { type: 'phase'; phase: PhaseType }
  | { type: 'start' | 'chunk' | 'delta' | 'complete' | 'error'; msg_id: string; model_id?: string; content?: string; delta?: string; base_sequence?: number; error?: string; phase?: PhaseType; round?: number; reply_to?: string; metadata?: Message['metadata'] }
  | { type: 'done' | 'cancel' | 'error'; status: TerminalStatus; error?: string }
  | { type: 'sources'; sources: EvidenceSource[] }
  | { type: 'search'; search: SearchTrace }
  | { type: 'research_status'; model_id: string; status: string; error?: string }
  | { type: 'context'; context_snapshot: ProjectSnapshot; configuration?: ResearchRun['options']['configuration'] }
  | { type: 'memory_status'; status: string; count?: number; error?: string }
  | { type: 'usage'; usage: RunUsageSummary }
  | { type: 'file_progress'; progress: FileReadingProgress }
))

type ObjectValue = Record<string, unknown>
const object = (value: unknown): value is ObjectValue => value !== null && typeof value === 'object' && !Array.isArray(value)
const text = (value: unknown): value is string => typeof value === 'string'
const id = (value: unknown) => text(value) && value.length > 0
const natural = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
const optional = (value: unknown, check: (value: unknown) => boolean) => value === undefined || value === null || check(value)
const list = (value: unknown, check: (item: unknown) => boolean) => Array.isArray(value) && value.every(check)
const strings = (value: unknown) => list(value, text)
const fields = (value: ObjectValue, names: string[], check: (item: unknown) => boolean) => names.every(name => check(value[name]))
const oneOf = (value: unknown, options: string[]) => text(value) && options.includes(value)
const phases = ['idle', 'proposal', 'debate', 'aggregation', 'chat', 'done', 'partial', 'failed', 'cancelled', 'interrupted']
const terminals = ['done', 'partial', 'failed', 'cancelled', 'interrupted']
const searchStatuses = ['planning', 'searching', 'complete', 'empty', 'failed', 'cancelled', 'interrupted']

function validDiscussion(entry: unknown) {
  const link = (item: unknown) => object(item) && fields(item, ['claim_id', 'proposal_message_id', 'author_id', 'text'], text)
    && optional(item.disposition, value => oneOf(value, ['修订', '保留', '撤回', '待核实']))
  return object(entry) && oneOf(entry.kind, ['proposal', 'review', 'response'])
    && optional(entry.invalid_references, strings)
    && optional(entry.claims, value => list(value, claim => object(claim) && fields(claim, ['id', 'kind', 'text'], text)))
    && optional(entry.challenges, value => list(value, link))
    && optional(entry.responses, value => list(value, link))
}

function validMetadata(value: unknown, runId: string): boolean {
  if (value === undefined || value === null) return true
  if (!object(value) || (value.run_id !== undefined && value.run_id !== runId)) return false
  if (!optional(value.status, text) || !['source_ids', 'citation_ids', 'unverified_citations'].every(key => optional(value[key], strings))) return false
  if (!optional(value.discussion, validDiscussion)
    || !optional(value.aggregation_fallback, entry => object(entry) && fields(entry, ['requested_model_id', 'reason'], text))) return false
  return optional(value.context, entry => object(entry)
    && optional(entry.source_visible_chars, map => object(map) && Object.values(map).every(natural))
    && optional(entry.omitted_source_ids, strings)
    && optional(entry.truncated_source_ids, strings)
    && optional(entry.included_history_rounds, values => list(values, natural))
    && optional(entry.summarized_history_rounds, values => list(values, natural))
    && ['omitted_history_messages', 'estimated_input_tokens', 'omitted_history_documents', 'omitted_history_images', 'history_input_tokens',
      'reserved_output_tokens', 'context_window', 'compressed_history_messages', 'compressed_discussion_sections']
      .every(key => optional(entry[key], natural)))
}

function validContext(value: unknown): boolean {
  if (!object(value) || !optional(value.memory_enabled, item => typeof item === 'boolean')) return false
  if (!optional(value.project, item => object(item) && id(item.id) && text(item.name) && natural(item.version)
    && object(item.profile) && Object.values(item.profile).every(text))) return false
  const records: [string, string[]][] = [
    ['core_memories', ['id', 'topic', 'content']], ['decisions', ['id', 'title', 'choice']],
    ['history', ['message_id', 'session_id', 'role', 'content']], ['changes', ['type']],
  ]
  return records.every(([key, names]) => optional(value[key], items => list(items, item => object(item) && fields(item, names, text))))
    && optional(value.knowledge_base_ids, strings)
}

function validConfiguration(value: unknown): boolean {
  return value === undefined || (object(value) && text(value.chief_id) && list(value.models, item => object(item)
    && fields(item, ['id', 'name', 'model_name', 'provider_name', 'origin'], text)))
}

function validUsage(value: unknown): boolean {
  if (!object(value) || !object(value.limits)) return false
  if (!optional(value.revision, natural)) return false
  if (!fields(value.limits, ['max_model_calls', 'max_search_calls', 'max_total_tokens', 'max_output_tokens', 'max_response_models'], natural)) return false
  if (!fields(value, ['model_calls', 'search_calls', 'reported_input_tokens', 'reported_output_tokens', 'unreported_model_calls',
    'accounted_tokens', 'running_calls', 'blocked_calls', 'overrun_tokens'], natural)) return false
  return list(value.calls, item => object(item) && fields(item, ['id', 'model_id', 'phase', 'status'], text)
    && oneOf(item.kind, ['model', 'search']) && natural(item.reserved_tokens)
    && ['input_tokens', 'output_tokens', 'elapsed_ms'].every(key => item[key] === null || natural(item[key]))
    && optional(item.reason, text))
}

function validReading(value: unknown): boolean {
  return object(value) && natural(value.revision) && text(value.updated_at)
    && list(value.documents, item => object(item) && id(item.id) && text(item.name) && text(item.detail)
      && oneOf(item.stage, ['text', 'visual', 'summary'])
      && oneOf(item.status, ['running', 'complete', 'partial', 'failed', 'cancelled'])
      && natural(item.completed) && natural(item.total) && natural(item.cached)
      && item.completed <= item.total && item.cached <= item.completed)
}

/** Reject an entire invalid event before it can advance the cursor or change UI state. */
export function parseStreamEvent(raw: string, sessionId: string, runId?: string, lastEventId = ''): StreamEvent | null {
  let value: unknown
  try { value = JSON.parse(raw) } catch { return null }
  if (!object(value) || !text(value.type)) return null
  if (value.type === 'heartbeat' || value.type === 'resync') {
    if ((value.session_id && value.session_id !== sessionId) || (value.run_id && value.run_id !== runId)) return null
    return { type: value.type }
  }
  if (!runId || value.run_id !== runId || value.session_id !== sessionId) return null
  const terminal = ['done', 'cancel', 'error'].includes(value.type) && value.msg_id === undefined
  if (value.sequence === undefined) { if (!terminal || value.event_id || lastEventId) return null }
  else if (!natural(value.sequence) || value.sequence < 1 || value.event_id !== `${runId}:${value.sequence}`
    || (lastEventId && lastEventId !== value.event_id)) return null
  let valid = false
  if (terminal) valid = oneOf(value.status, terminals) && optional(value.error, text)
  else switch (value.type) {
    case 'phase': valid = oneOf(value.phase, phases); break
    case 'delta':
      valid = id(value.msg_id) && text(value.delta) && natural(value.base_sequence)
        && value.base_sequence > 0 && natural(value.sequence) && value.base_sequence < value.sequence
        && value.content === undefined && optional(value.phase, item => oneOf(item, phases))
        && optional(value.model_id, id) && optional(value.round, item => natural(item) && item > 0)
        && optional(value.reply_to, text) && validMetadata(value.metadata, runId)
      break
    case 'start': case 'chunk': case 'complete': case 'error':
      valid = id(value.msg_id) && optional(value.reply_to, text) && validMetadata(value.metadata, runId)
        && optional(value.error, text) && optional(value.content, text)
        && (value.type === 'start' || text(value.content) || (value.type === 'error' && text(value.error)))
        && (value.type === 'chunk' ? optional(value.phase, item => oneOf(item, phases)) && optional(value.model_id, id)
          && optional(value.round, item => natural(item) && item > 0)
          : id(value.model_id) && oneOf(value.phase, phases) && natural(value.round) && value.round > 0)
      break
    case 'sources':
      valid = list(value.sources, item => object(item) && item.run_id === runId && id(item.id)
        && fields(item, ['model_id', 'title', 'url', 'excerpt', 'retrieved_at'], text) && object(item.locator)
        && oneOf(item.kind, ['web', 'document', 'memory', 'history']) && optional(item.published_at, text))
      break
    case 'search': {
      const item = value.search
      valid = object(item) && item.run_id === runId && id(item.id) && natural(item.result_count)
        && fields(item, ['model_id', 'phase', 'query', 'provider', 'created_at'], text)
        && oneOf(item.status, searchStatuses) && optional(item.error, text) && optional(item.elapsed_ms, natural)
      break
    }
    case 'research_status': valid = id(value.model_id) && oneOf(value.status, searchStatuses) && optional(value.error, text); break
    case 'context': valid = validContext(value.context_snapshot) && validConfiguration(value.configuration); break
    case 'memory_status': valid = oneOf(value.status, ['extracting', 'complete', 'failed', 'cancelled']) && optional(value.count, natural) && optional(value.error, text); break
    case 'usage': valid = validUsage(value.usage); break
    case 'file_progress': valid = validReading(value.progress); break
  }
  return valid ? value as StreamEvent : null
}
