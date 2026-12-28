<script lang="ts">
// Register the grammars once per module, even when mounting many conversation rounds.
import { marked } from 'marked'
import hljs from 'highlight.js/lib/core'
import javascript from 'highlight.js/lib/languages/javascript'
import typescript from 'highlight.js/lib/languages/typescript'
import python from 'highlight.js/lib/languages/python'
import json from 'highlight.js/lib/languages/json'
import bash from 'highlight.js/lib/languages/bash'
import xml from 'highlight.js/lib/languages/xml'
import css from 'highlight.js/lib/languages/css'
import sql from 'highlight.js/lib/languages/sql'
import markdown from 'highlight.js/lib/languages/markdown'
hljs.registerLanguage('javascript', javascript)
hljs.registerLanguage('typescript', typescript)
hljs.registerLanguage('python', python)
hljs.registerLanguage('json', json)
hljs.registerLanguage('bash', bash)
hljs.registerLanguage('xml', xml)
hljs.registerLanguage('css', css)
hljs.registerLanguage('sql', sql)
hljs.registerLanguage('markdown', markdown)
import DOMPurify from 'dompurify'
import 'highlight.js/styles/github.css'

marked.setOptions({ breaks: true, gfm: true })
</script>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, useId, watch } from 'vue'
import type { CitationSource } from '@/utils/evidence'
import { documentSource, safeSourceUrl } from '@/utils/evidence'
import { useDiscussionStream } from '@/composables/useDiscussionStream'
import CitationPreview from '@/components/research/CitationPreview.vue'
import DocumentPreview from '@/components/knowledge/DocumentPreview.vue'
import { createMarkdownBlocks } from '@/utils/markdownBlocks'

const props = defineProps<{
  content: string
  inline?: boolean
  streaming?: boolean
  disableLinks?: boolean
  sources?: CitationSource[]
}>()

const root = ref<HTMLElement>()
const visibleContent = shallowRef(props.content)
let nearViewport = true
let visibility: IntersectionObserver | undefined
// Defer only intermediate long text. A terminal update must reach the DOM even
// when the reader has scrolled away and the empty answer has no intersection.
watch([() => props.content, () => props.streaming], ([value, streaming]) => {
  if (!streaming || nearViewport || value.length < 1200) visibleContent.value = value
})
onMounted(() => {
  visibility = new IntersectionObserver(entries => {
    nearViewport = entries.some(entry => entry.isIntersecting)
    if (nearViewport) visibleContent.value = props.content
  }, { rootMargin: '800px 0px' })
  if (root.value) visibility.observe(root.value)
})
watch(root, (element, previous) => {
  if (previous) visibility?.unobserve(previous)
  if (element) visibility?.observe(element)
})
const cardId = useId()
const activeCitation = ref<{ source: CitationSource; anchor: HTMLElement }>()
const documentPreview = ref<ReturnType<typeof documentSource>>()
let leaveTimer: ReturnType<typeof setTimeout> | undefined
let pinned = false
let dismissedAnchor: HTMLElement | undefined
function cancelLeave() { clearTimeout(leaveTimer) }
function closeCitation(restoreFocus = false) {
  cancelLeave()
  const anchor = activeCitation.value?.anchor
  anchor?.removeAttribute('aria-describedby')
  anchor?.setAttribute('aria-expanded', 'false')
  activeCitation.value = undefined
  pinned = false
  if (anchor) dismissedAnchor = anchor
  if (restoreFocus && anchor?.isConnected) anchor.focus({ preventScroll: true })
}
function leaveCitation() {
  cancelLeave()
  leaveTimer = setTimeout(() => {
    if (pinned || activeCitation.value?.anchor === document.activeElement || document.getElementById(cardId)?.contains(document.activeElement)) return
    closeCitation()
  }, 240)
}
function blurCitation() { pinned = false; leaveCitation() }
function citationTarget(event: Event) {
  return event.target instanceof Element ? event.target.closest<HTMLElement>('[data-citation-id]') : null
}
function openCitation(anchor: HTMLElement) {
  const source = props.sources?.find(item => item.id === anchor.dataset.citationId)
  if (!source) return
  cancelLeave()
  if (activeCitation.value?.anchor !== anchor) {
    activeCitation.value?.anchor.removeAttribute('aria-describedby')
    activeCitation.value?.anchor.setAttribute('aria-expanded', 'false')
    pinned = false
  }
  activeCitation.value = { source, anchor }
  anchor.setAttribute('aria-describedby', cardId)
  anchor.setAttribute('aria-expanded', 'true')
}
function pointerOver(event: PointerEvent) {
  const anchor = citationTarget(event)
  if (event.pointerType === 'touch' || !anchor || anchor === dismissedAnchor) return
  openCitation(anchor)
}
function pointerOut(event: PointerEvent) {
  const anchor = citationTarget(event)
  if (!anchor || (event.relatedTarget instanceof Node && anchor.contains(event.relatedTarget))) return
  dismissedAnchor = undefined
  leaveCitation()
}
function focusIn(event: FocusEvent) {
  const anchor = citationTarget(event)
  if (anchor && anchor !== dismissedAnchor) openCitation(anchor)
}
function focusOut(event: FocusEvent) {
  const target = event.relatedTarget
  if (target instanceof Node && (activeCitation.value?.anchor.contains(target) || document.getElementById(cardId)?.contains(target))) return
  pinned = false
  leaveCitation()
}
function keydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && activeCitation.value) {
    event.preventDefault(); event.stopPropagation(); closeCitation(true)
  } else if (event.key === 'ArrowDown' && citationTarget(event)) {
    event.preventDefault()
    openCitation(citationTarget(event)!)
    void nextTick(() => document.getElementById(cardId)?.querySelector<HTMLElement>('button, a')?.focus())
  }
}
async function showDocument(source: CitationSource) {
  const preview = documentSource(source)
  closeCitation(true)
  await nextTick()
  documentPreview.value = preview
}
async function openHistory(sessionId: string) {
  closeCitation()
  await useDiscussionStream().switchSession(sessionId)
}
watch([() => props.content, () => props.sources], async () => {
  await nextTick()
  const active = activeCitation.value
  if (!active) return
  const source = props.sources?.find(item => item.id === active.source.id)
  if (!active.anchor.isConnected || !source) closeCitation()
  else activeCitation.value = { source, anchor: active.anchor }
})
onBeforeUnmount(() => { visibility?.disconnect(); cancelLeave(); closeCitation() })

const renderer = new marked.Renderer()
const baseText = renderer.text.bind(renderer)
const byNumber = computed(() => new Map(props.sources?.map(source => [source.citation_number, source])))
const linksDisabled = computed(() => !!props.streaming || !!props.disableLinks)
// Failed or cancelled replies still disable links when code highlighting resumes.
const renderContext = computed(() => JSON.stringify([!!props.streaming, linksDisabled.value,
  props.sources?.map(source => [source.id, source.citation_number, safeSourceUrl(source)]) || []]))

function pill(number: number) {
  if (linksDisabled.value) return undefined
  const source = byNumber.value.get(number)
  if (!source || !/^[WDMH][a-f0-9]{12}$/.test(source.id)) return undefined
  const url = safeSourceUrl(source)
  const attributes = `class="citation-pill" data-citation-id="${source.id}" aria-label="来源 ${number}，预览" aria-haspopup="dialog" aria-expanded="false"`
  const href = url.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;')
  return url ? `<a ${attributes} href="${href}" target="_blank" rel="noopener noreferrer">${number}</a>`
    : `<button type="button" ${attributes}>${number}</button>`
}
// Never let a partial response open a URL, fetch a remote image or create
// controls resembling the source preview. Only a finalized, linked source
// may use the numbered citation UI. This also protects older saved responses.
function escapeHtml(value: string) {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}
function webLink(href: string, body: string) {
  if (linksDisabled.value) return body
  try {
    const url = new URL(href)
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return body
    return '<a target="_blank" rel="noopener noreferrer" href="' + escapeHtml(url.href) + '">' + body + '</a>'
  } catch {
    return body
  }
}
renderer.link = token => {
  const match = /^来源\s*(\d+)$/.exec(token.text.trim())
  if (match) {
    const number = Number(match[1])
    const source = byNumber.value.get(number)
    if (source && safeSourceUrl(source)) {
      try {
        if (new URL(token.href).href === safeSourceUrl(source)) return pill(number) || '〔来源〕'
      } catch { /* No destination from the answer may override the evidence URL. */ }
    }
    return linksDisabled.value ? '〔来源〕' : '〔来源未核实〕'
  }
  if (/^[WDMH][a-f0-9]{12}$/.test(token.text)) return linksDisabled.value ? '〔来源〕' : '〔来源未核实〕'
  return webLink(token.href, renderer.parser.parseInline(token.tokens))
}
renderer.image = token => webLink(token.href, escapeHtml(token.text.trim() || '查看图片'))
renderer.text = token => {
  const text = baseText(token)
  return linksDisabled.value ? text.replace(/\[(?:[WDMH][a-f0-9]{12}|来源 \d+)\]/g, '〔来源〕')
    : text.replace(/\[来源 (\d+)\]/g, (label, number) => pill(Number(number)) || label)
}
renderer.html = ({ text }) => {
  // Marked can emit inline opening and closing tags separately.
  if (/^<\/?(?:b|i|em|strong|sub|sup|s|del|u|code|kbd|mark|br)\s*\/?>$/i.test(text)) return text
  return DOMPurify.sanitize(text, {
    ALLOWED_TAGS: ['br', 'div', 'span', 'p', 'table', 'tbody', 'thead', 'tfoot', 'tr', 'th', 'td', 'ul', 'ol', 'li',
      'strong', 'em', 'sub', 'sup', 'del', 'pre', 'code', 'kbd', 'blockquote', 'mark'],
    ALLOWED_ATTR: ['rowspan', 'colspan'], ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false,
  })
}

function safeLanguageClass(language: string) {
  return language.replace(/[^a-zA-Z0-9_-]/g, '')
}

renderer.code = ({ text, lang }: { text: string; lang?: string }) => {
  const language = safeLanguageClass(lang || '')
  // Unknown/very large code is still copyable, without repeatedly guessing ten grammars.
  let highlighted = text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')

  if (!props.streaming && text.length <= 16000 && language && hljs.getLanguage(language)) {
    try {
      highlighted = hljs.highlight(text, { language }).value
    } catch { /* Keep escaped plain text for an unsupported grammar. */ }
  }

  return `<div class="hljs-code-block">
    <div class="hljs-header">
      <span class="hljs-lang">${language || 'code'}</span>
      <button type="button" class="hljs-copy-btn">复制</button>
    </div>
    <pre><code class="hljs${language ? ' language-' + language : ''}">${highlighted}</code></pre>
  </div>`
}

const sanitize = (raw: string) => DOMPurify.sanitize(raw, {
  ADD_ATTR: ['target', 'rel', 'class'],
  FORBID_TAGS: ['style', 'img', 'video', 'audio', 'source', 'iframe', 'form', 'svg', 'math'],
  FORBID_ATTR: linksDisabled.value ? ['href', 'src', 'srcset', 'style'] : ['src', 'srcset', 'style'],
})
const renderBlocks = createMarkdownBlocks(tokens => sanitize(marked.parser(tokens, { renderer })))
const blocks = computed(() => {
  if (props.inline || visibleContent.value.length < 1200) { renderBlocks.clear(); return null }
  // Citation destinations can arrive after the text, or change on restoration.
  // Include them in cache validity rather than freezing an earlier plain link.
  return renderBlocks.render(visibleContent.value, renderContext.value)
})
// Avoid one visibility observer in the layout engine per paragraph. Keep each
// block keyed within a stable group so appending text preserves selection.
const sections = computed(() => {
  const items = blocks.value
  if (!items) return []
  const result: string[][] = []
  for (let i = 0; i < items.length; i += 12) result.push(items.slice(i, i + 12))
  return result
})
const rendered = computed(() => {
  const raw = props.inline
    ? marked.parseInline(visibleContent.value, { renderer }) as string
    : marked.parse(visibleContent.value, { renderer }) as string

  return sanitize(raw)
})

async function handleMarkdownClick(event: MouseEvent) {
  const citation = citationTarget(event)
  if (citation && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
    event.preventDefault()
    if (pinned && activeCitation.value?.anchor === citation) { closeCitation(true); return }
    dismissedAnchor = undefined
    openCitation(citation)
    pinned = true
    if (!event.detail) await nextTick(() => document.getElementById(cardId)?.querySelector<HTMLElement>('button, a')?.focus())
    return
  }
  const target = event.target as HTMLElement | null
  const button = target?.closest<HTMLButtonElement>('.hljs-copy-btn')
  if (!button) return

  const code = button.closest('.hljs-code-block')?.querySelector('code')?.textContent || ''
  if (props.inline) {
    return
  }
  try {
    await navigator.clipboard.writeText(code)
    button.textContent = '已复制'
    window.setTimeout(() => {
      button.textContent = '复制'
    }, 1600)
  } catch {
    button.textContent = '复制失败'
    window.setTimeout(() => {
      button.textContent = '复制'
    }, 1600)
  }
}
</script>

<template>
  <div
    v-if="!blocks"
    ref="root"
    class="markdown-body"
    v-html="rendered"
    :class="{ 'markdown-inline': inline }"
    @click="handleMarkdownClick"
    @pointerover="pointerOver" @pointerout="pointerOut" @focusin="focusIn" @focusout="focusOut" @keydown="keydown"
  />
  <div v-else ref="root" class="markdown-body markdown-blocks" :class="{ 'long-answer-blocks': blocks.length >= 120 }"
    @click="handleMarkdownClick"
    @pointerover="pointerOver" @pointerout="pointerOut" @focusin="focusIn" @focusout="focusOut" @keydown="keydown">
    <div v-for="(section, index) in sections" :key="index" v-memo="section" class="markdown-section">
      <div v-for="(html, offset) in section" :key="offset" class="markdown-block" v-html="html" />
    </div>
  </div>
  <CitationPreview v-if="activeCitation" :source="activeCitation.source" :anchor="activeCitation.anchor" :card-id="cardId"
    @close="closeCitation" @enter="cancelLeave" @leave="leaveCitation" @blur="blurCitation" @document="showDocument(activeCitation.source)" @history="openHistory" />
  <DocumentPreview v-if="documentPreview" :kb-id="documentPreview.kb" :doc-id="documentPreview.doc" :filename="documentPreview.filename"
    :initial-page="documentPreview.page" :version="documentPreview.version" @close="documentPreview = undefined" />
</template>

<style>
@import 'highlight.js/styles/github.css';

.markdown-body {
  font-size: var(--font-size-reading);
  line-height: 1.7;
  color: inherit;
  word-break: break-word;
}

/* Bound layout invalidation to the answer whose text is changing. */
.markdown-body:not(.markdown-inline) { contain: layout style; }

.markdown-body > :first-child {
  margin-top: 0;
}

.markdown-body > :last-child {
  margin-bottom: 0;
}

/* Keep the original document flow; only changed block HTML is replaced. */
.markdown-section, .markdown-block { display: contents; }
@media screen {
  .long-answer-blocks > .markdown-section { display: block; content-visibility: auto; contain-intrinsic-block-size: auto 900px; }
}
.markdown-section:first-child > .markdown-block:first-child > :first-child { margin-top: 0; }
.markdown-section:last-child > .markdown-block:last-child > :last-child { margin-bottom: 0; }

.markdown-body h1,
.markdown-body h2,
.markdown-body h3,
.markdown-body h4 {
  margin: var(--space-2xl) 0 var(--space-md);
  font-weight: 600;
  line-height: 1.4;
}

.markdown-body h1 { font-size: 1.25em; }
.markdown-body h2 { font-size: 1.15em; }
.markdown-body h3 { font-size: 1.08em; }

.markdown-body p {
  margin: var(--space-xs) 0;
}

.markdown-body ul,
.markdown-body ol {
  margin: var(--space-xs) 0;
  padding-left: 20px;
}

.markdown-body li {
  margin: var(--space-xs) 0;
}

.markdown-body strong {
  font-weight: 600;
}

.markdown-body code:not(.hljs) {
  font-family: var(--font-family-mono);
  font-size: 0.9em;
  padding: 1px var(--space-xs);
  background: var(--bg-disabled);
  border-radius: var(--radius-sm);
  color: var(--gray-800);
}

.markdown-body pre {
  margin: 0;
  padding: 0;
  background: none;
  border: none;
  border-radius: 0;
  overflow: visible;
}

.markdown-body table {
  width: 100%;
  border-collapse: collapse;
  margin: var(--space-lg) 0;
  font-size: 0.9em;
}

.markdown-body th,
.markdown-body td {
  padding: var(--space-xs) var(--space-md);
  border: 1px solid var(--border-color-medium);
  text-align: left;
}

.markdown-body th {
  background: var(--bg-page);
  font-weight: 600;
}

.markdown-body blockquote {
  margin: var(--space-lg) 0;
  padding: var(--space-xs) var(--space-md);
  border-left: 3px solid var(--border-color-input);
  color: var(--text-tertiary);
  background: var(--gray-50);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
}

.markdown-body hr {
  margin: var(--space-2xl) 0;
  border: none;
  border-top: 1px solid var(--border-color);
}

.markdown-body a {
  color: var(--color-primary);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.markdown-body .citation-pill { display: inline-flex; align-items: center; justify-content: center; min-width: 22px; height: 21px; box-sizing: border-box; padding: 0 6px; margin: 0 2px; vertical-align: 2px; border: 1px solid var(--gray-200); border-radius: 7px; background: var(--gray-0); color: var(--gray-700); text-decoration: none; font-size: var(--font-size-caption); line-height: 1; font-weight: 500; font-family: inherit; cursor: pointer; transition: background 140ms, border-color 140ms; }
.markdown-body .citation-pill:hover, .markdown-body .citation-pill[aria-expanded="true"] { background: var(--gray-100); border-color: var(--gray-300); color: var(--gray-950); }
.markdown-body .citation-pill:focus-visible { outline: 2px solid var(--gray-600); outline-offset: 3px; }
@media(pointer:coarse) { .markdown-body .citation-pill { min-width: 28px; height: 28px; margin: 0 3px; } }
@media(prefers-reduced-motion:reduce) { .markdown-body .citation-pill { transition: none; } }

.markdown-inline {
  display: inline;
}

.markdown-inline p {
  display: inline;
  margin: 0;
}

.hljs-code-block {
  margin: var(--space-lg) 0;
  border: 1px solid var(--border-color-medium);
  border-radius: var(--radius-lg);
  overflow: hidden;
  max-width: 100%;
}

.hljs-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: var(--space-xs) var(--space-md);
  background: var(--gray-50);
  border-bottom: 1px solid var(--border-color-medium);
  font-size: var(--font-size-meta);
}

.hljs-lang {
  color: var(--text-tertiary);
  font-weight: 600;
  font-family: var(--font-family-mono);
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.hljs-copy-btn {
  border: none;
  background: transparent;
  color: var(--text-muted);
  cursor: pointer;
  font-size: var(--font-size-meta);
  padding: 1px var(--space-xs);
  border-radius: var(--radius-sm);
  transition: all 0.15s ease;
  user-select: none;
}

.hljs-copy-btn:hover {
  color: var(--text-primary);
  background: var(--border-color);
}

.hljs-code-block pre {
  margin: 0 !important;
  padding: var(--space-md) var(--space-md) !important;
  background: var(--bg-input) !important;
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: thin;
  scrollbar-color: var(--scrollbar-thumb) transparent;
}

.hljs-code-block pre::-webkit-scrollbar {
  width: 0;
  height: 1px;
}

.hljs-code-block pre::-webkit-scrollbar-track {
  background: transparent;
}

.hljs-code-block pre::-webkit-scrollbar-thumb {
  background: var(--scrollbar-thumb);
  border-radius: var(--radius-md);
}

.hljs-code-block pre::-webkit-scrollbar-thumb:hover {
  background: var(--scrollbar-thumb-hover);
}

.hljs-code-block code {
  font-family: var(--font-family-mono) !important;
  font-size: 0.82em !important;
  line-height: 1.6 !important;
  background: none !important;
  padding: 0 !important;
  color: inherit !important;
  white-space: pre;
}
</style>
