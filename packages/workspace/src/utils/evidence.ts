import type { EvidenceSource, Message } from '@/types'
export type CitationSource = EvidenceSource & { citation_number: number }

// Only reuse a citation from the same immutable evidence record and visibility
// limit. The lookup stays local and never becomes part of a copied quotation.
const origins = new WeakMap<CitationSource, { source: EvidenceSource; size?: number }>()

export function messageCitations(message: Message | undefined, sources: Map<string, Map<string, EvidenceSource>>, previous?: CitationSource[]): CitationSource[] {
  const metadata = message?.metadata
  const run = sources.get(metadata?.run_id || '')
  if (!run || !metadata?.citation_ids?.length) return previous?.length === 0 ? previous : []
  const citations: CitationSource[] = []
  for (const [index, id] of metadata.citation_ids.entries()) {
    const source = run.get(id)
    if (!source) continue
    const size = metadata.context?.source_visible_chars?.[id]
    const prior = previous?.[citations.length]
    const origin = prior && origins.get(prior)
    if (prior?.citation_number === index + 1 && origin?.source === source && origin.size === size) {
      citations.push(prior)
      continue
    }
    const excerpt = typeof size === 'number' && size < source.excerpt.length
      ? Array.from(source.excerpt).slice(0, Math.max(0, size)).join('') : source.excerpt
    const citation = { ...source, citation_number: index + 1, excerpt }
    origins.set(citation, { source, size })
    citations.push(citation)
  }
  return previous?.length === citations.length && citations.every((item, i) => item === previous[i]) ? previous : citations
}

export function safeSourceUrl(source: EvidenceSource) {
  try {
    const url = new URL(source.url)
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : ''
  } catch { return '' }
}

export function sourceGlyph(source: EvidenceSource) {
  return source.kind === 'web' ? 'globe' : source.kind === 'document' ? 'proposal' : source.kind === 'history' ? 'chat' : 'layers'
}

export function sourceOrigin(source: EvidenceSource) {
  if (source.kind === 'web') {
    try { return new URL(safeSourceUrl(source)).hostname.replace(/^www\./, '') } catch { return '网络资料' }
  }
  if (source.kind === 'document') {
    const position = source.locator.position as { page?: number; section?: string } | undefined
    return [position?.page ? `第 ${position.page} 页` : position?.section || '文档原文', `v${source.locator.index_version || 0}`].join(' · ')
  }
  return source.kind === 'history' ? '历史消息原文' : `记忆快照 · v${source.locator.version || 1}`
}

// Only cite sources matched to this answer, in its own numbering. Never copy
// private memory values, history excerpts or internal record IDs as footnotes.
export function copyWithSources(content: string, citations: CitationSource[]) {
  const references = citations.map(source => {
    const label = '[来源 ' + source.citation_number + '] '
    if (source.kind === 'memory') return label + '本地记忆'
    if (source.kind === 'history') return label + '历史会话'
    const title = source.title.replace(/\s+/g, ' ').trim()
    const origin = source.kind === 'web' ? safeSourceUrl(source) : sourceOrigin(source)
    return label + [title, origin].filter(Boolean).join(' · ')
  })
  return references.length ? content + '\n\n引用来源\n' + references.join('\n') : content
}

export function documentSource(source: EvidenceSource) {
  const { kb_id, doc_id, chunk_order, index_version } = source.locator
  return typeof kb_id === 'string' && typeof doc_id === 'string'
    ? { kb: kb_id, doc: doc_id, filename: source.title, page: Math.floor(Number(chunk_order || 0) / 20) + 1, version: Number(index_version || 0) }
    : undefined
}
