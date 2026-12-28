<script setup lang="ts">
import { computed } from 'vue'
import type { Message } from '@/types'
import { readableDiscussion } from '@/utils/discussionText'
import { useResearch } from '@/composables/useResearch'
import { messageCitations, type CitationSource } from '@/utils/evidence'
import MarkdownRenderer from '@/components/ui/MarkdownRenderer.vue'
const props = defineProps<{ message?: Message; fallback?: string }>()
const { sourceIndex } = useResearch()
const citations = computed<CitationSource[]>(previous => messageCitations(props.message, sourceIndex.value, previous))
const body = computed(() => {
  const item = props.message
  if (!item?.content) return ['failed', 'cancelled', 'interrupted'].includes(item?.metadata?.status || '') ? '' : props.fallback || ''
  return item.metadata?.status === 'streaming' && (item.phase === 'proposal' || item.phase === 'debate')
    ? readableDiscussion(item.content, true) : item.content
})
</script>

<template>
  <MarkdownRenderer :streaming="message?.metadata?.status === 'streaming'" :content="body" :sources="citations"
    :disable-links="!!message?.metadata?.status && message.metadata.status !== 'complete'" />
</template>
