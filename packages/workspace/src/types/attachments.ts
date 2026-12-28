export interface ChatAttachment { id: string; name: string; kind: 'image' | 'document'; mime_type: string; size: number; estimated_tokens?: number }
export interface AttachmentCapabilities {
  groups: { id: string; label: string; extensions: string[]; max_bytes: number }[]
  extensions: string[]; max_files: number; max_total_bytes: number
  max_text_tokens: number | null; max_total_tokens: number | null; max_pdf_pages: number | null; max_image_pixels: number; image_max_edge: number
}
export interface AttachmentDraft { key: string; file: File; preview?: string; status: 'uploading' | 'ready' | 'error'; progress: number; attachment?: ChatAttachment; error?: string; controller?: AbortController }
export interface AttachmentReading {
  id: string
  name: string
  mode: 'full' | 'retrieval' | 'traversal'
  coverage?: 'partial' | 'complete'
  shared?: boolean
  reader_model?: string
  read_parts?: number
  total_parts?: number
  method?: string
  warnings: string[]
}

export interface FileReadingProgress {
  revision: number
  updated_at: string
  documents: { id: string; name: string; stage: 'text' | 'visual' | 'summary'; completed: number; total: number; cached: number; status: 'running' | 'complete' | 'partial' | 'failed' | 'cancelled'; detail: string }[]
}
