export interface DocumentPosition {
  page?: number | null
  section?: string
  section_number?: number
  offset_start?: number
  offset_end?: number
  index_version?: number
}
export interface KnowledgeDocument {
  id: string
  filename: string
  file_type: string
  file_size: number
  status: string
  chunk_count: number
  stage: string
  version: number
  error: string
  can_retry: boolean
  embedding: { status?: string; method?: string; error?: string }
  metadata: { page_count?: number; blank_pages?: number[] }
  created_at: string
}
export interface DocumentChunk { id: string; content: string; position: DocumentPosition; order: number }
export interface DocumentHit {
  chunk_id: string
  content_with_weight: string
  doc_id: string
  docnm_kwd: string
  kb_id: string
  position: DocumentPosition
  index_version: number
  chunk_order: number
}
export interface DocumentSearch {
  chunks: DocumentHit[]
  total: number
  method: string
  warnings: string[]
  truncated: boolean
  rerank?: { status: 'disabled' | 'applied' | 'failed'; model: string | null; candidates: number }
}
export interface ParserCapabilities { extensions: string[]; optional: { extension: string; available: boolean; package: string }[]; max_bytes: number; max_pages: number; ocr: boolean }
