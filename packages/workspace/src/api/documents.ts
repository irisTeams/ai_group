import { request } from '@/api'
import type { DocumentChunk, DocumentSearch, KnowledgeDocument, ParserCapabilities } from '@/types/documents'

const base = (id: string) => `/api/knowledge/bases/${encodeURIComponent(id)}`
export const documentApi = {
  capabilities: () => request<ParserCapabilities>('/api/knowledge/capabilities'),
  list: (id: string, signal?: AbortSignal) => request<{ items: KnowledgeDocument[] }>(`${base(id)}/documents`, { signal }),
  upload: (id: string, file: File) => {
    const body = new FormData()
    body.append('file', file)
    return request<{ doc_id: string }>(`${base(id)}/upload`, { method: 'POST', body }, 60_000)
  },
  retry: (id: string, doc: string) => request(`${base(id)}/documents/${encodeURIComponent(doc)}/retry`, { method: 'POST' }),
  remove: (id: string, doc: string) => request(`${base(id)}/documents/${encodeURIComponent(doc)}`, { method: 'DELETE' }),
  chunks: (id: string, doc: string, page = 1, version?: number) => request<{ items: DocumentChunk[]; total: number; filename: string }>(`${base(id)}/documents/${encodeURIComponent(doc)}/chunks?page=${page}${version === undefined ? '' : '&expected_version=' + version}`),
  search: (id: string, question: string) => request<DocumentSearch>('/api/search/', {
    method: 'POST', body: JSON.stringify({ kb_ids: [id], question, page_size: 8 }),
  }, 60_000),
}
