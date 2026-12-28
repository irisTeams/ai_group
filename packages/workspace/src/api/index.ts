import type { AIModel, ModelProvider, Session, KnowledgeBase, EmbeddingConfig, RerankConfig } from '@/types'
import type { SearchSettings, SearchSettingsInput, ResearchSnapshot, TaskIntent } from '@/types'
import { ApiError, responseError } from './errors'
export { ApiError } from './errors'

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '')
export const apiUrl = (path: string) => `${API_BASE}/${path.replace(/^\/+/, '')}`
const REQUEST_TIMEOUT_MS = 30_000

type RequestOptions = RequestInit & { onHeaders?: (headers: Headers) => void }

export async function request<T>(path: string, init: RequestOptions = {}, timeoutMs = REQUEST_TIMEOUT_MS): Promise<T> {
  const { onHeaders, ...options } = init
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs)

  const abort = () => controller.abort()
  options.signal?.addEventListener('abort', abort, { once: true })
  if (options.signal?.aborted) controller.abort()
  try {
    const headers = new Headers(options.headers)
    if (!(options.body instanceof FormData) && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
    const res = await fetch(apiUrl(path), { ...options, headers, signal: controller.signal })
    if (res.ok && (res.status === 204 || res.status === 205 || options.method === 'HEAD')) return undefined as T
    const text = await res.text()
    if (res.ok && !text.trim() && options.method === 'DELETE') return undefined as T
    let body: unknown
    try { body = JSON.parse(text) } catch { /* Neither HTML nor raw provider text is a service message. */ }
    if (!res.ok) throw new ApiError(responseError(res.status, body), res.status)
    if (body === null || typeof body !== 'object') {
      throw new ApiError('服务返回了无法读取的响应，请稍后重试', res.status)
    }
    onHeaders?.(res.headers)
    return body as T
  } catch (error) {
    if (options.signal?.aborted) throw new DOMException('请求已取消', 'AbortError')
    if (controller.signal.aborted) throw new ApiError('请求超时，请稍后重试', 408)
    if (error instanceof ApiError) throw error
    throw new ApiError('无法连接应用服务，请检查连接后重试', 0)
  } finally {
    window.clearTimeout(timeout)
    options.signal?.removeEventListener('abort', abort)
  }
}

interface ListResponse<T> {
  items: T[]
  total: number
}

export interface CreateModelConfigBody {
  name: string
  provider_id: string
  model_name: string
  api_base: string
  api_key: string
  icon: string
  color: string
  description?: string
  context_window?: number | null
  accepts_image?: boolean
}

export interface ModelCatalogItem {
  id: string
  name: string
  context_window: number | null
  accepts_image?: boolean | null
}

export interface CreateModelConnectionBody {
  provider_id?: string
  provider_name: string
  api_base: string
  api_key: string
  model_name: string
  name: string
  context_window?: number
  accepts_image?: boolean
}

export interface CreateEmbeddingConfigBody {
  name: string
  provider: string
  model_name: string
  api_base: string
  api_key: string
  dimension: number
  icon: string
  color: string
}

export interface CreateRerankConfigBody {
  name: string
  provider: string
  model_name: string
  api_base: string
  api_key: string
  icon: string
  color: string
}

export interface CreateSessionBody {
  project_id?: string | null
  use_memory?: boolean
  recall_history?: boolean
  title: string
  model_ids?: string[]
}

export interface AddMessageBody {
  type: 'user' | 'ai'
  model_id?: string
  content: string
  phase: string
  reply_to?: string
  round?: number
}

export interface ApiMessage {
  id: string
  session_id: string
  type: 'user' | 'ai'
  model_id?: string | null
  content: string
  phase: string
  reply_to?: string | null
  round: number
  created_at: string
  metadata?: import('@/types').Message['metadata']
}

async function searchSettings(options: RequestInit = {}) {
  let etag: string | undefined
  const settings = await request<SearchSettings>('/api/research/settings', {
    ...options, onHeaders: headers => { etag = headers.get('ETag') || undefined },
  })
  return { ...settings, etag }
}

export const api = {

  getSearchSettings() {
    return searchSettings()
  },

  getBudgetSettings() {
    return request<import('@/types').BudgetLimits>('/api/research/budget')
  },
  saveBudgetSettings(settings: Partial<import('@/types').BudgetLimits>) {
    return request<import('@/types').BudgetLimits>('/api/research/budget', { method: 'PUT', body: JSON.stringify(settings) })
  },

  saveSearchSettings(settings: SearchSettingsInput, etag?: string) {
    return searchSettings({ method: 'PUT', headers: etag ? { 'If-Match': etag } : undefined, body: JSON.stringify(settings) })
  },

  testSearchSettings(settings: SearchSettingsInput, query: string, etag?: string) {
    return request<import('@/types').SearchTestResult>(
      '/api/research/test', { method: 'POST', headers: etag ? { 'If-Match': etag } : undefined, body: JSON.stringify({ settings, query }) },
      70_000,
    )
  },

  getResearchSnapshot(sessionId: string) {
    return request<ResearchSnapshot>(`/api/research/sessions/${sessionId}`)
  },

  // ── Models / Providers ──

  async listProviders() {
    const data = await request<ListResponse<ModelProvider>>('/api/models/providers')
    return data.items
  },

  async listModelConfigs() {
    const data = await request<ListResponse<AIModel>>('/api/models/configs')
    return data.items
  },

  async createModelConfig(body: CreateModelConfigBody) {
    return request<{ id: string }>('/api/models/configs', { method: 'POST', body: JSON.stringify(body) })
  },

  async discoverModels(body: { api_base: string; api_key: string }, signal?: AbortSignal) {
    return request<ListResponse<ModelCatalogItem>>('/api/models/catalog', { method: 'POST', body: JSON.stringify(body), signal })
  },

  async createModelConnection(body: CreateModelConnectionBody) {
    return request<{ id: string }>('/api/models/connections', { method: 'POST', body: JSON.stringify(body) })
  },

  async createModelConnections(body: Pick<CreateModelConnectionBody, 'provider_name' | 'api_base' | 'api_key'> & {
    models: Pick<CreateModelConnectionBody, 'model_name' | 'name' | 'context_window' | 'accepts_image'>[]
  }) {
    return request<{ ids: string[]; skipped_ids: string[] }>('/api/models/connections/batch', { method: 'POST', body: JSON.stringify(body) })
  },

  async updateModelConfig(id: string, body: Partial<CreateModelConfigBody>) {
    return request<{ id: string }>(`/api/models/configs/${id}`, { method: 'PUT', body: JSON.stringify(body) })
  },

  async deleteModelConfig(id: string) {
    return request<void>(`/api/models/configs/${id}`, { method: 'DELETE' })
  },

  async toggleModel(id: string) {
    return request<{ id: string; enabled: boolean }>(`/api/models/configs/${id}/toggle`, { method: 'POST' })
  },

  async setChiefJudge(modelId: string) {
    return request<void>('/api/models/chief-judge', { method: 'POST', body: JSON.stringify({ model_id: modelId }) })
  },

  async getChiefJudge() {
    return request<{ id: string | null; name: string | null }>('/api/models/chief-judge')
  },

  // ── Sessions ──

  async listSessions() {
    const data = await request<ListResponse<Session>>('/api/sessions/')
    return data.items
  },

  async createSession(body: CreateSessionBody) {
    return request<{ id: string; title: string }>('/api/sessions/', { method: 'POST', body: JSON.stringify(body) })
  },

  async getSession(id: string, page?: { limit: number; before?: number }) {
    const query = new URLSearchParams()
    if (page) query.set('round_limit', String(page.limit))
    if (page?.before) query.set('before_round', String(page.before))
    return request<Session>(`/api/sessions/${id}${page ? '?' + query : ''}`)
  },

  async sessionTitleUpdates(ids: string[]) {
    const query = new URLSearchParams(ids.map(id => ['session_ids', id]))
    const data = await request<ListResponse<Pick<Session, 'id' | 'title' | 'title_status'>>>(`/api/sessions/title-updates?${query}`)
    return data.items
  },

  async deleteSession(id: string) {
    return request<void>(`/api/sessions/${id}`, { method: 'DELETE' })
  },

  async updateSession(id: string, body: { title?: string; model_ids?: string[] }) {
    return request<Session>(`/api/sessions/${id}`, { method: 'PUT', body: JSON.stringify(body) })
  },

  async addMessage(sessionId: string, body: AddMessageBody) {
    return request<{ id: string }>(`/api/sessions/${sessionId}/messages`, { method: 'POST', body: JSON.stringify(body) })
  },

  async editAndResend(sessionId: string, messageId: string, content: string, requestId: string) {
    return request<{ session_id: string; round: number; run_id: string; user_msg: ApiMessage }>(
      `/api/sessions/${sessionId}/messages/${messageId}/resend`, {
        method: 'POST', body: JSON.stringify({ content, request_id: requestId }),
      })
  },

  // ── Knowledge Bases ──

  async listKnowledgeBases() {
    const data = await request<ListResponse<KnowledgeBase>>('/api/knowledge/bases')
    return data.items
  },

  async createKnowledgeBase(body: { name: string; description?: string; file_type?: string }) {
    return request<{ id: string }>('/api/knowledge/bases', { method: 'POST', body: JSON.stringify(body) })
  },

  async deleteKnowledgeBase(id: string) {
    return request<void>(`/api/knowledge/bases/${id}`, { method: 'DELETE' })
  },

  async toggleKnowledgeBase(id: string) {
    return request<{ id: string; enabled: boolean }>(`/api/knowledge/bases/${id}/toggle`, { method: 'POST' })
  },

  // ── Discussion ──

  async startDiscussion(sessionId: string, question: string, webSearch = false, requestId?: string, modelIds?: string[], taskIntent?: TaskIntent, attachmentIds: string[] = [], knowledgeBaseIds?: string[], chiefId?: string) {
    return request<{ message: string; session_id: string; phase: string; round: number; run_id: string; user_msg: ApiMessage }>('/api/discussion/start', {
      method: 'POST',
      body: JSON.stringify({ session_id: sessionId, question, web_search: webSearch, request_id: requestId, model_ids: modelIds, chief_judge_id: chiefId, task_intent: taskIntent, knowledge_base_ids: knowledgeBaseIds, ...(attachmentIds.length ? { attachment_ids: attachmentIds } : {}) }),
    })
  },

  async cancelDiscussion(sessionId: string, runId?: string) {
    return request<{ message: string }>(`/api/discussion/cancel/${sessionId}`, { method: 'POST', body: JSON.stringify({ run_id: runId }) })
  },

  async getDiscussionStatus(sessionId: string) {
    return request<{ session_id: string; phase: string; message_count: number }>(`/api/discussion/status/${sessionId}`)
  },

  // ── Single Chat ──

  async sendSingleChat(sessionId: string, modelId: string, message: string, webSearch = false, requestId?: string, taskIntent?: TaskIntent, attachmentIds: string[] = [], knowledgeBaseIds?: string[]) {
    return request<{ message: string; session_id: string; user_msg_id: string; round: number; run_id: string; user_msg: ApiMessage }>('/api/chat/send', {
      method: 'POST',
      body: JSON.stringify({ session_id: sessionId, model_id: modelId, message, web_search: webSearch, request_id: requestId, task_intent: taskIntent, knowledge_base_ids: knowledgeBaseIds, ...(attachmentIds.length ? { attachment_ids: attachmentIds } : {}) }),
    })
  },

  // ── Embedding Configs ──

  async listEmbeddingConfigs() {
    const data = await request<ListResponse<EmbeddingConfig>>('/api/embedding/configs')
    return data.items
  },

  async createEmbeddingConfig(body: CreateEmbeddingConfigBody) {
    return request<{ id: string }>('/api/embedding/configs', { method: 'POST', body: JSON.stringify(body) })
  },

  async updateEmbeddingConfig(id: string, body: Partial<CreateEmbeddingConfigBody>) {
    return request<{ id: string }>(`/api/embedding/configs/${id}`, { method: 'PUT', body: JSON.stringify(body) })
  },

  async deleteEmbeddingConfig(id: string) {
    return request<void>(`/api/embedding/configs/${id}`, { method: 'DELETE' })
  },

  async toggleEmbeddingConfig(id: string) {
    return request<{ id: string; enabled: boolean }>(`/api/embedding/configs/${id}/toggle`, { method: 'POST' })
  },

  async setDefaultEmbeddingConfig(id: string) {
    return request<{ id: string }>(`/api/embedding/configs/${id}/set-default`, { method: 'POST' })
  },

  // ── Rerank Configs ──

  async listRerankConfigs() {
    const data = await request<ListResponse<RerankConfig>>('/api/rerank/configs')
    return data.items
  },

  async createRerankConfig(body: CreateRerankConfigBody) {
    return request<{ id: string }>('/api/rerank/configs', { method: 'POST', body: JSON.stringify(body) })
  },

  async updateRerankConfig(id: string, body: Partial<CreateRerankConfigBody>) {
    return request<{ id: string }>(`/api/rerank/configs/${id}`, { method: 'PUT', body: JSON.stringify(body) })
  },

  async deleteRerankConfig(id: string) {
    return request<void>(`/api/rerank/configs/${id}`, { method: 'DELETE' })
  },

  async toggleRerankConfig(id: string) {
    return request<{ id: string; enabled: boolean }>(`/api/rerank/configs/${id}/toggle`, { method: 'POST' })
  },

  async setDefaultRerankConfig(id: string) {
    return request<{ id: string }>(`/api/rerank/configs/${id}/set-default`, { method: 'POST' })
  },
}
