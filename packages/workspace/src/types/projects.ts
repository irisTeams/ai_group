export interface ProjectProfile {
  goal: string
  background: string
  constraints: string
  options: string
  unknowns: string
  deadline: string
}
export interface ProjectInput {
  name: string
  profile: ProjectProfile
  include_personal: boolean
  allow_web_search: boolean
  allowed_model_ids: string[]
  knowledge_base_ids: string[]
  archived: boolean
  expected_version?: number
}
export interface Project extends ProjectInput { id: string; version: number; created_at: string; updated_at: string }
export interface SessionContext { project_id: string | null; use_memory: boolean; recall_history: boolean }
export interface MemorySettings { enabled: boolean; recall_history: boolean; suggest_after_run: boolean }
export interface RecordSource { message_id: string; session_id: string; round: number; role: string; model_id?: string; evidence_ids?: string[] }
export interface MemoryInput {
  scope_key: string
  topic: string
  kind: 'fact' | 'constraint' | 'preference' | 'progress' | 'note'
  content: string
  status: 'candidate' | 'confirmed'
  source_message_ids: string[]
  expires_at: string | null
  expected_version?: number
}
export interface MemoryRecord extends Omit<MemoryInput, 'status' | 'source_message_ids'> {
  id: string
  version: number
  sources: RecordSource[]
  origin?: 'automatic' | 'manual'
  status: 'candidate' | 'confirmed' | 'rejected' | 'archived' | 'forgotten'
  expired: boolean
  conflict?: MemoryRecord | null
  created_at: string
  updated_at: string
}
export interface Milestone { id: string; title: string; due_date: string; status: 'todo' | 'doing' | 'done' | 'dropped'; progress: string }
export interface DecisionInput {
  title: string
  choice: string
  rationale: string
  alternatives: string
  objections: string
  review_condition: string
  review_date: string
  milestones: Milestone[]
  status: 'active' | 'revisit' | 'completed' | 'archived'
  source_message_ids: string[]
  expected_version?: number
}
export interface DecisionRecord extends Omit<DecisionInput, 'source_message_ids'> {
  id: string; project_id: string; version: number; sources: RecordSource[]; created_at: string; updated_at: string
}
export interface HistoryHit {
  message_id: string; session_id: string; round: number; role: string; content: string
  offset_start: number; offset_end: number; truncated: boolean; score: number; created_at: string
}
export interface RecordRevision { version: number; snapshot: Record<string, unknown>; reason: string; created_at: string }
export interface ContextChange {
  type: string; field?: string; before?: string; after?: string; topic?: string; change?: string; id?: string
  milestone_id?: string; version?: number; previous_version?: number
}
export interface ProjectSnapshot {
  schema_version?: number
  memory_enabled?: boolean
  auto_capture_enabled?: boolean
  memory_request?: 'remember' | 'forget'
  memory_selection?: { available: number; omitted: number; shadowed: number }
  project?: Project | null
  core_memories?: MemoryRecord[]
  decisions?: DecisionRecord[]
  history?: HistoryHit[]
  changes?: ContextChange[]
  knowledge_base_ids?: string[]
  documents?: import('./documents').DocumentHit[]
  document_retrieval?: { method: string; warnings: string[]; total: number; truncated?: boolean; rerank?: { status: string; model: string | null; candidates: number } }
}
