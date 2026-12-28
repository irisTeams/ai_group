<script setup lang="ts">
import { ref, useId } from 'vue'
import type { EvidenceSource } from '@/types'
import { documentSource, safeSourceUrl, sourceGlyph as glyph, sourceOrigin as origin } from '@/utils/evidence'
import { searchChannelName } from '@/utils/searchChannels'
import Icon from '@/components/ui/Icon.vue'
import DocumentPreview from '@/components/knowledge/DocumentPreview.vue'
const props = withDefaults(defineProps<{ sources: EvidenceSource[]; label?: string }>(), { label: '条来源' })
const emit = defineEmits<{ history: [sessionId: string] }>()
const open = ref(false)
const id = useId()
const preview = ref<{ kb: string; doc: string; filename: string; page: number; version: number }>()
function showDocument(source: EvidenceSource) {
  preview.value = documentSource(source)
}
</script>
<template>
  <div v-if="sources.length" class="source-list">
    <button class="sources-trigger" :aria-expanded="open" :aria-controls="id" @click="open = !open">
      <span class="source-stack" aria-hidden="true"><span v-for="source in sources.slice(0, 3)" :key="source.id"><Icon :name="glyph(source)" :size="13" /></span><span v-if="sources.length > 3" class="source-overflow">+{{ sources.length - 3 }}</span></span>
      <span>{{ sources.length }} {{ label }}</span><Icon name="chevron-down" :size="12" :class="{ rotated: open }" />
    </button>
    <ol v-if="open" :id="id" class="source-rows">
      <li v-for="(source, index) in sources" :key="source.id">
        <span class="source-mark" aria-hidden="true"><Icon :name="glyph(source)" :size="15" /></span>
        <div class="source-body"><div class="source-origin"><span>{{ origin(source) }}</span><span>{{ index + 1 }}</span></div>
          <a v-if="safeSourceUrl(source)" :href="safeSourceUrl(source)" target="_blank" rel="noopener noreferrer" class="source-title">{{ source.title }}<Icon name="arrow-up-right" :size="12" /></a><strong v-else class="source-title">{{ source.title }}</strong>
          <p>{{ source.excerpt }}</p>
          <small v-if="source.kind === 'web'"><template v-if="typeof source.locator.provider === 'string'">{{ searchChannelName(source.locator.provider) }} · </template>{{ source.published_at ? `发布于 ${source.published_at} · ` : '' }}检索于 {{ new Date(source.retrieved_at).toLocaleString('zh-CN') }}</small>
          <button v-if="source.kind === 'document' && source.locator.doc_id" class="source-link" @click="showDocument(source)">打开文档原文<Icon name="arrow-up-right" :size="12" /></button>
          <button v-if="typeof source.locator.session_id === 'string'" class="source-link" @click="emit('history', source.locator.session_id)">打开原会话<Icon name="arrow-up-right" :size="12" /></button>
        </div>
      </li>
    </ol>
    <DocumentPreview v-if="preview" :kb-id="preview.kb" :doc-id="preview.doc" :filename="preview.filename" :initial-page="preview.page" :version="preview.version" @close="preview = undefined" />
  </div>
</template>
<style scoped>
.source-list { margin: 12px 0; min-width: 0; }.sources-trigger { display: inline-flex; align-items: center; gap: 9px; padding: 6px 0; border: 0; background: transparent; color: var(--text-tertiary); font-size: var(--font-size-meta); }.sources-trigger:hover, .sources-trigger:focus-visible { color: var(--text-primary); }.source-stack { display: flex; align-items: center; padding-right: 2px; }.source-stack > span { display: grid; place-items: center; width: 24px; height: 24px; margin-left: -6px; border: 1px solid var(--gray-200); border-radius: 50%; background: var(--gray-0); box-shadow: 0 0 0 2px var(--gray-0); color: var(--gray-600); }.source-stack > span:first-child { margin-left: 0; }.source-stack .source-overflow { font-size: var(--font-size-caption); }.sources-trigger > .ui-icon { transition: transform 160ms; }.rotated { transform: rotate(180deg); }.source-rows { list-style: none; padding: 0; margin: 8px 0 0; border: 1px solid var(--border-color); border-radius: 10px; overflow: hidden; }.source-rows > li { display: flex; align-items: flex-start; gap: 12px; padding: 16px; border-bottom: 1px solid var(--border-color-light); }.source-rows > li:last-child { border-bottom: 0; }.source-mark { flex: 0 0 27px; height: 29px; border: 1px solid var(--gray-200); background: var(--gray-0); border-radius: 6px; display: grid; place-items: center; color: var(--text-tertiary); }.source-body { min-width: 0; flex: 1; }.source-origin { display: flex; justify-content: space-between; gap: 12px; color: var(--text-tertiary); font-size: var(--font-size-caption); line-height: 1.6; overflow-wrap: anywhere; }.source-origin > span:last-child { color: var(--text-muted); }.source-title { display: inline-flex; gap: 6px; align-items: center; font-size: var(--font-size-ui); line-height: 1.7; font-weight: 500; margin-top: 4px; color: var(--text-primary); text-decoration: none; overflow-wrap: anywhere; } a.source-title:hover { text-decoration: underline; text-underline-offset: 3px; }.source-body > p { margin: 8px 0 0; font-size: var(--font-size-meta); line-height: 1.85; color: var(--text-secondary); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 190px; overflow: auto; }.source-body > small { display: block; font-size: var(--font-size-caption); line-height: 1.8; color: var(--text-muted); margin-top: 8px; }.source-link { display: flex; align-items: center; gap: 5px; border: 0; background: none; padding: 0; margin-top: 10px; font-size: var(--font-size-caption); color: var(--text-tertiary); }.source-link:hover { color: var(--text-primary); }
@media(max-width:600px) { .source-rows > li { padding: 14px 12px; gap: 10px; } }
@media(prefers-reduced-motion:reduce) { .sources-trigger > .ui-icon { transition: none; } }
</style>
