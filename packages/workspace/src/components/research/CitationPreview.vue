<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { EvidenceSource } from '@/types'
import { safeSourceUrl, sourceGlyph, sourceOrigin } from '@/utils/evidence'
import { searchChannelName } from '@/utils/searchChannels'
import Icon from '@/components/ui/Icon.vue'

const props = defineProps<{ source: EvidenceSource; anchor: HTMLElement; cardId: string }>()
const emit = defineEmits<{ close: [restoreFocus: boolean]; enter: []; leave: []; blur: []; document: [source: EvidenceSource]; history: [sessionId: string] }>()
const card = ref<HTMLElement>()
const style = ref<Record<string, string>>({ visibility: 'hidden' })
const url = computed(() => safeSourceUrl(props.source))
const date = computed(() => {
  const value = new Date(props.source.retrieved_at)
  return Number.isNaN(value.getTime()) ? '' : value.toLocaleDateString('zh-CN')
})

function position() {
  const el = card.value
  if (!el || !props.anchor.isConnected) { emit('close', false); return }
  const rect = props.anchor.getBoundingClientRect()
  const width = Math.min(340, window.innerWidth - 24)
  el.style.width = `${width}px`
  const height = Math.min(el.scrollHeight, window.innerHeight - 32)
  if (rect.bottom < 0 || rect.top > window.innerHeight) { emit('close', false); return }
  const left = Math.min(Math.max(12, rect.left - 12), window.innerWidth - width - 12)
  const above = rect.bottom + height + 10 > window.innerHeight && rect.top > height + 10
  const top = Math.max(12, Math.min(above ? rect.top - height - 8 : rect.bottom + 8, window.innerHeight - height - 12))
  style.value = { width: `${width}px`, left: `${left}px`, top: `${top}px`, visibility: 'visible',
    transformOrigin: `${Math.max(12, rect.left - left + rect.width / 2)}px ${above ? 'bottom' : 'top'}` }
}
function keydown(event: KeyboardEvent) {
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); emit('close', true) }
}
function onToggle(event: Event) {
  if ((event as ToggleEvent).newState === 'closed') emit('close', false)
}
function outside(event: Event) {
  if (event.target instanceof Node && !card.value?.contains(event.target) && !props.anchor.contains(event.target)) emit('close', false)
}
function escape(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('close', props.anchor === document.activeElement || !!card.value?.contains(document.activeElement))
  }
}
function otherPreview(event: Event) {
  if ((event as CustomEvent).detail !== props.cardId) emit('close', false)
}
function focusOut(event: FocusEvent) {
  if (event.relatedTarget instanceof Node && (card.value?.contains(event.relatedTarget) || props.anchor.contains(event.relatedTarget))) return
  emit('blur')
}
onMounted(async () => {
  document.dispatchEvent(new CustomEvent('ai-group-citation-open', { detail: props.cardId }))
  card.value?.showPopover()
  await nextTick()
  if (!card.value?.isConnected) return
  position()
  window.addEventListener('resize', position)
  window.addEventListener('scroll', position, true)
  document.addEventListener('pointerdown', outside)
  document.addEventListener('keydown', escape)
  document.addEventListener('ai-group-citation-open', otherPreview)
})
watch(() => [props.anchor, props.source.id], () => { void nextTick(position) })
onBeforeUnmount(() => {
  window.removeEventListener('resize', position)
  window.removeEventListener('scroll', position, true)
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('keydown', escape)
  document.removeEventListener('ai-group-citation-open', otherPreview)
})
</script>

<template>
  <aside ref="card" :id="cardId" popover="manual" role="dialog" aria-label="引用来源预览" class="citation-preview" :style="style"
    @toggle="onToggle" @keydown="keydown" @pointerenter="emit('enter')" @pointerleave="emit('leave')" @focusin="emit('enter')" @focusout="focusOut">
    <header><span class="citation-source-icon"><Icon :name="sourceGlyph(source)" :size="16" /></span><span>{{ sourceOrigin(source) }}</span><button type="button" aria-label="关闭来源预览" @click="emit('close', true)"><Icon name="x" :size="14" /></button></header>
    <h3>{{ source.title }}</h3>
    <p class="citation-excerpt">{{ source.excerpt || '此来源未提供可用摘录。' }}</p>
    <small v-if="source.kind === 'web' && date"><template v-if="typeof source.locator.provider === 'string'">{{ searchChannelName(source.locator.provider) }} · </template>{{ source.published_at ? `发布于 ${source.published_at} · ` : '' }}检索于 {{ date }}</small>
    <footer v-if="url || source.kind === 'document' || typeof source.locator.session_id === 'string'">
      <a v-if="url" :href="url" target="_blank" rel="noopener noreferrer">打开来源网页<Icon name="arrow-up-right" :size="13" /></a>
      <button v-else-if="source.kind === 'document'" type="button" @click="emit('document', source)">查看文档原文<Icon name="arrow-up-right" :size="13" /></button>
      <button v-else-if="typeof source.locator.session_id === 'string'" type="button" @click="emit('history', source.locator.session_id)">打开原会话<Icon name="arrow-up-right" :size="13" /></button>
    </footer>
  </aside>
</template>

<style scoped>
.citation-preview { position: fixed; inset: auto; margin: 0; box-sizing: border-box; max-height: calc(100dvh - 32px); overflow: auto; padding: 16px; border: 1px solid var(--gray-200); border-radius: 12px; background: var(--gray-0); color: var(--text-primary); box-shadow: 0 6px 24px var(--alpha-00000012), 0 1px 4px var(--alpha-00000008); font-family: var(--font-family); animation: citation-in 140ms ease-out; }
header { display: flex; align-items: center; gap: 8px; color: var(--text-tertiary); font-size: var(--font-size-caption); } header > span:nth-child(2) { flex: 1; min-width: 0; overflow-wrap: anywhere; }.citation-source-icon { width: 28px; height: 28px; flex: 0 0 28px; display: grid; place-items: center; border: 1px solid var(--gray-200); border-radius: 7px; background: var(--gray-0); }
header button { display: grid; place-items: center; width: 28px; height: 28px; border: 0; border-radius: 6px; background: transparent; color: var(--gray-600); } header button:hover { background: var(--gray-100); } h3 { margin: 12px 0 8px; font-size: var(--font-size-body); line-height: 1.7; font-weight: 550; overflow-wrap: anywhere; }.citation-excerpt { max-height: 168px; overflow: auto; margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--font-size-ui); line-height: 1.85; color: var(--text-secondary); } small { display: block; margin-top: 12px; font-size: var(--font-size-caption); line-height: 1.6; color: var(--text-tertiary); } footer { margin-top: 14px; padding-top: 10px; border-top: 1px solid var(--border-color-light); } footer a, footer button { display: inline-flex; align-items: center; gap: 6px; padding: 3px 0; background: none; border: 0; color: var(--text-secondary); text-decoration: none; font-size: var(--font-size-meta); } footer a:hover, footer button:hover { text-decoration: underline; text-underline-offset: 3px; }
:is(a, button):focus-visible { outline: 2px solid var(--gray-600); outline-offset: 3px; }
@keyframes citation-in { from { opacity: 0; transform: scale(.97) translateY(2px); } }
@media(pointer:coarse) { header button { width: 36px; height: 36px; } footer a, footer button { min-height: 40px; } }
@media(prefers-reduced-motion:reduce) { .citation-preview { animation: none; } }
</style>
