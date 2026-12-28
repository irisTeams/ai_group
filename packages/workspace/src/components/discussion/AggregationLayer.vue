<script setup lang="ts">
import type { Message } from '@/types'
import { useMessageIdentity } from '@/composables/useMessageIdentity'
import MessageContent from '@/components/chat/MessageContent.vue'
import MessageActions from '@/components/chat/MessageActions.vue'
import StatusRing from '@/components/ui/StatusRing.vue'
import MessageStatus from '@/components/chat/MessageStatus.vue'
import MessageSources from '@/components/chat/MessageSources.vue'
defineProps<{ message: Message }>()
const { messageIdentity, identity } = useMessageIdentity()
</script>
<template>
  <article class="final-answer message-shell">
    <h2 class="final-meta">
      <StatusRing :status="message.metadata?.status || 'empty'" />
      <strong>综合建议</strong><span>由 {{ messageIdentity(message).name }} 汇总</span>
    </h2>
    <p v-if="message.metadata?.aggregation_fallback" class="fallback-note" role="status">
      原汇总模型 {{ identity(message.metadata.aggregation_fallback.requested_model_id, message.metadata.run_id).name }}
      {{ message.metadata.aggregation_fallback.reason }}，本轮由 {{ messageIdentity(message).name }} 代为汇总。
    </p>
    <MessageStatus :message="message" />
    <MessageContent :message="message" />
    <MessageSources :message="message" />
    <MessageActions :content="message.content" :created-at="message.created_at" />
  </article>
</template>
<style scoped>
.fallback-note { margin-bottom: 12px; color: var(--text-secondary); font-size: var(--font-size-ui); }
.final-answer { padding: 12px 0 6px; font-size: var(--font-size-reading); line-height: 1.85; }
.final-meta { display: flex; align-items: center; gap: 9px; margin: 0 0 14px; color: var(--text-primary); font-size: var(--font-size-reading); overflow-wrap: anywhere; }
.final-meta strong { font-weight: 600; flex: none; }
.final-meta span { font-weight: 400; color: var(--text-tertiary); font-size: var(--font-size-ui); }
.final-answer > .message-meta { margin-top: 12px; }
</style>
