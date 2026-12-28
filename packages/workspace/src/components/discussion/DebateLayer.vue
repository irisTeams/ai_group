<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Message } from '@/types'
import { useMessageIdentity } from '@/composables/useMessageIdentity'
import { useDiscussion } from '@/composables/useDiscussion'
import { useResearch } from '@/composables/useResearch'
import MessageContent from '@/components/chat/MessageContent.vue'
import MessageSources from '@/components/chat/MessageSources.vue'
import MessageStatus from '@/components/chat/MessageStatus.vue'
import Icon from '@/components/ui/Icon.vue'
const props = defineProps<{ message: Message; keepOpen?: boolean }>()
const { isStreaming, phase } = useDiscussion()
const { identity, messageIdentity } = useMessageIdentity()
const { runById } = useResearch()
const expanded = ref(false)
const focusLabels = { quantities: '核对数值', options: '比较方案', sources: '核对依据', assumptions: '检验前提' }
const target = computed(() => {
  const metadata = props.message.metadata
  const model = metadata?.discussion?.review_target_model_id
  return model && model !== props.message.model_id ? identity(model, metadata?.run_id).name : ''
})
const focus = computed(() => {
  const key = props.message.metadata?.discussion?.review_focus
  return key ? focusLabels[key] : ''
})
watch(() => isStreaming.value && phase.value === 'debate'
  && ['queued', 'running'].includes(runById.value.get(props.message.metadata?.run_id || '')?.status || ''),
value => { if (value || !props.keepOpen) expanded.value = value }, { immediate: true })
function toggled(event: Event) { expanded.value = (event.currentTarget as HTMLDetailsElement).open }
</script>

<template>
  <details class="debate-entry" :open="expanded" @toggle="toggled">
    <summary>
      <Icon name="debate" :size="16" />
      <strong>{{ messageIdentity(message).name }}</strong>
      <span v-if="message.metadata?.discussion?.kind === 'response'">回应质疑</span>
      <span v-else-if="target" class="review-target">审阅 {{ target }}</span>
      <span v-else>审阅意见</span>
      <span v-if="target && focus" class="review-focus">{{ focus }}</span>
      <MessageStatus :message="message" compact />
      <Icon name="chevron-down" :size="14" />
    </summary>
    <div v-if="expanded" class="debate-content">
      <MessageStatus :message="message" />
      <MessageContent :message="message" />
      <MessageSources :message="message" />
    </div>
  </details>
</template>

<style scoped>
.debate-entry { border: 1px solid var(--gray-200); border-radius: 12px; margin-bottom: 8px; background: var(--gray-0); }
summary { list-style: none; display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px; cursor: pointer; padding: 13px 15px; color: var(--text-secondary); }
summary::-webkit-details-marker { display: none; }
summary strong, .review-target { overflow-wrap: anywhere; min-width: 0; }
.review-focus { padding-inline-start: 10px; border-inline-start: 1px solid var(--gray-200); line-height: 1.15; }
summary strong { font-size: var(--font-size-ui); font-weight: 550; }
summary span { font-size: var(--font-size-meta); color: var(--text-muted); }
summary > :last-child { margin-left: auto; transition: transform .2s; }
details[open] summary > :last-child { transform: rotate(180deg); }
.debate-content { margin: 2px 18px 18px 24px; padding-left: 14px; border-left: 1px solid var(--gray-200); font-size: var(--font-size-reading); line-height: 1.85; color: var(--gray-700); }
@media (max-width: 560px) {
  summary { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 6px 8px; }
  summary > :last-child { grid-column: 3; grid-row: 1; }
  summary > :not(:first-child, :last-child) { grid-column: 2; }
  .review-focus { border: 0; padding: 0; }
}
</style>
