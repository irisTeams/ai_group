
export interface AIModel {
  id: string
  name: string
  icon: string
  color: string
  description: string
  provider_id: string
  model_name: string
  api_base: string
  is_chief_judge: boolean
  enabled: boolean
  has_api_key: boolean
  context_window: number
  accepts_image?: boolean
  sort_order: number
}

export interface ModelProvider {
  id: string
  name: string
  icon: string
  color: string
  api_base: string
  description: string
  sort_order: number
}

export type PhaseType = 'idle' | 'proposal' | 'debate' | 'aggregation' | 'done' | 'chat' | 'partial' | 'failed' | 'cancelled' | 'interrupted'

export type ChatMode = 'discussion' | 'single'
export type TaskIntent = 'decision' | 'quick' | 'research' | 'planning'

export interface ClaimLink {
  claim_id: string
  proposal_message_id: string
  author_id: string
  text: string
  source_ids?: string[]
  disposition?: '修订' | '保留' | '撤回' | '待核实'
}

export interface DiscussionMetadata {
  kind: 'proposal' | 'review' | 'response'
  invalid_references?: string[]
  claims?: { id: string; kind: string; text: string; source_ids?: string[] }[]
  challenges?: ClaimLink[]
  responses?: ClaimLink[]
  review_target_model_id?: string
  review_focus?: 'quantities' | 'options' | 'sources' | 'assumptions'
}

export interface MessageContext {
  attachments?: import('./attachments').AttachmentReading[]
  source_visible_chars?: Record<string, number>
  omitted_source_ids?: string[]
  truncated_source_ids?: string[]
  included_history_rounds?: number[]
  summarized_history_rounds?: number[]
  history_input_tokens?: number
  omitted_history_images?: number
  omitted_history_documents?: number
  omitted_history_messages?: number
  compressed_history_messages?: number
  compressed_discussion_sections?: number
  estimated_input_tokens?: number
  reserved_output_tokens?: number
  context_window?: number
}

export interface Message {
  id: string
  session_id: string
  type: 'user' | 'ai'
  model_id?: string
  content: string
  phase: PhaseType
  reply_to?: string
  round: number
  created_at: string
  metadata?: { aggregation_fallback?: { requested_model_id: string; reason: string }; attachments?: import('./attachments').ChatAttachment[]; run_id?: string; status?: string; finish_reason?: 'length' | 'content_filter'; error?: string; error_code?: string; source_ids?: string[]; citation_ids?: string[]; unverified_citations?: string[]; discussion?: DiscussionMetadata; context?: MessageContext }
}

export interface Session {
  id: string
  title: string
  title_status?: 'idle' | 'pending' | 'running' | 'complete' | 'failed' | 'manual' | 'cancelled'
  project_id?: string | null
  context?: import('./projects').SessionContext
  preview: string
  phase: PhaseType
  model_ids: string[]
  chief_judge_id?: string
  is_discussing: boolean
  message_count: number
  messages?: Message[]
  timeline?: { remaining: number; research: ResearchSnapshot }
  created_at: string
  updated_at: string
}

export interface KnowledgeBase {
  id: string
  name: string
  description: string
  file_type: string
  file_size: string
  status: string
  enabled: boolean
  doc_count: number
  chunk_count: number
  created_at: string
}

export interface EmbeddingConfig {
  id: string
  name: string
  icon: string
  color: string
  description: string
  provider: string
  model_name: string
  api_base: string
  has_api_key?: boolean
  dimension: number
  enabled: boolean
  is_default: boolean
  sort_order: number
  created_at: string
}

export interface RerankConfig {
  id: string
  name: string
  icon: string
  color: string
  description: string
  provider: string
  model_name: string
  api_base: string
  has_api_key?: boolean
  enabled: boolean
  is_default: boolean
  sort_order: number
  created_at: string
}

export interface SearchSettings {
  ready: boolean
  deepseek_enabled: boolean
  has_api_key: boolean
}

export interface SearchSettingsInput {
  deepseek_enabled: boolean
  api_key?: string
  clear_api_key?: boolean
}

export interface SearchTestResult {
  status: 'ok' | 'empty'
  provider: 'deepseek'
  result_count: number
  elapsed_ms: number
  results: { title: string; url: string; excerpt: string }[]
}

export interface EvidenceSource {
  id: string
  run_id: string
  search_id?: string
  model_id: string
  kind: 'web' | 'document' | 'memory' | 'history'
  title: string
  url: string
  excerpt: string
  published_at?: string
  retrieved_at: string
  locator: Record<string, unknown>
}

export interface SearchTrace {
  id: string
  run_id: string
  model_id: string
  message_id?: string
  phase: string
  query: string
  provider: string
  status: 'planning' | 'searching' | 'complete' | 'empty' | 'failed' | 'cancelled' | 'interrupted'
  error?: string
  result_count: number
  elapsed_ms?: number
  created_at: string
}

export interface ResearchRun {
  id: string
  round: number
  mode: 'single' | 'discussion'
  status: string
  options: { model_ids?: string[]; knowledge_base_ids?: string[]; web_search?: boolean; task_intent?: TaskIntent; configuration?: { chief_id: string; models: { id: string; name: string; model_name: string; provider_name: string; origin: string }[] }; [key: string]: unknown }
  context_snapshot: import('./projects').ProjectSnapshot
  stats: Record<string, unknown> & { usage?: RunUsageSummary; reading?: import('./attachments').FileReadingProgress; deliberation?: { unanswered_claim_ids: string[]; pending_verification_claim_ids?: string[]; budget_skipped_claim_ids: string[]; response_models_attempted: string[]; response_model_limit: number } }
  error?: string
  created_at: string
  finished_at?: string
}

export interface BudgetLimits {
  enforce_limits?: boolean
  max_model_calls: number
  max_search_calls: number
  max_total_tokens: number
  max_output_tokens: number
  max_response_models: number
}

export interface RunUsageSummary {
  revision?: number
  limits: BudgetLimits
  model_calls: number
  search_calls: number
  reported_input_tokens: number
  reported_output_tokens: number
  unreported_model_calls: number
  accounted_tokens: number
  running_calls: number
  blocked_calls: number
  overrun_tokens: number
  calls: { id: string; model_id: string; kind: string; phase: string; status: string; input_tokens: number | null; output_tokens: number | null; reserved_tokens: number; elapsed_ms: number | null; reason?: string }[]
}

export interface ResearchSnapshot {
  runs: ResearchRun[]
  searches: SearchTrace[]
  sources: EvidenceSource[]
}
