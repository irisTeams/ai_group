import { request } from './index'
import type { Project, ProjectInput, MemoryInput, MemoryRecord, MemorySettings, SessionContext, DecisionInput, DecisionRecord, HistoryHit, RecordRevision } from '@/types/projects'

export const projectApi = {
  list: () => request<{ items: Project[] }>('/api/projects'),
  save: (body: ProjectInput, id?: string) => request<Project>(`/api/projects${id ? '/' + id : ''}`, { method: id ? 'PUT' : 'POST', body: JSON.stringify(body) }),
  context: (id: string) => request<SessionContext>(`/api/sessions/${id}/context`),
  setContext: (id: string, body: Partial<SessionContext>) => request<SessionContext>(`/api/sessions/${id}/context`, { method: 'PUT', body: JSON.stringify(body) }),
  settings: () => request<MemorySettings>('/api/memory/settings'),
  saveSettings: (body: Partial<MemorySettings>) => request<MemorySettings>('/api/memory/settings', { method: 'PUT', body: JSON.stringify(body) }),
  memories: (scope: string) => request<{ items: MemoryRecord[]; core_char_limit: number; core_char_used: number }>('/api/memory/items?scope_key=' + encodeURIComponent(scope)),
  saveMemory: (body: MemoryInput, id?: string) => request<MemoryRecord>('/api/memory/items' + (id ? '/' + id : ''), { method: id ? 'PUT' : 'POST', body: JSON.stringify(body) }),
  confirm: (item: MemoryRecord) => request<MemoryRecord>(`/api/memory/items/${item.id}/confirm`, { method: 'POST', body: JSON.stringify({ expected_version: item.version, replace_id: item.conflict?.id, replace_version: item.conflict?.version }) }),
  reject: (item: MemoryRecord) => request<MemoryRecord>(`/api/memory/items/${item.id}/reject`, { method: 'POST', body: JSON.stringify({ expected_version: item.version }) }),
  archive: (item: MemoryRecord) => request<MemoryRecord>(`/api/memory/items/${item.id}/archive`, { method: 'POST', body: JSON.stringify({ expected_version: item.version }) }),
  forget: (item: MemoryRecord) => request<{ message: string }>(`/api/memory/items/${item.id}?expected_version=${item.version}`, { method: 'DELETE' }),
  extract: (sessionId: string, modelId: string) => request<{ items: MemoryRecord[] }>('/api/memory/extract', { method: 'POST', body: JSON.stringify({ session_id: sessionId, model_id: modelId }) }, 60000),
  decisions: (projectId: string) => request<{ items: DecisionRecord[] }>(`/api/projects/${projectId}/decisions`),
  saveDecision: (projectId: string, body: DecisionInput, id?: string) => request<DecisionRecord>(`/api/projects/${projectId}/decisions${id ? '/' + id : ''}`, { method: id ? 'PUT' : 'POST', body: JSON.stringify(body) }),
  history: (projectId: string, query: string) => request<{ items: HistoryHit[] }>(`/api/projects/${projectId}/history?query=${encodeURIComponent(query)}`),
  versions: (kind: string, id: string) => request<{ items: RecordRevision[] }>(`/api/records/${kind}/${id}/versions`),
  restore: (kind: string, id: string, current: number, version: number) => request(`/api/records/${kind}/${id}/restore`, { method: 'POST', body: JSON.stringify({ expected_version: current, restore_version: version }) }),
}
