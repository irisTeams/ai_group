<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import type { Message } from '@/types'
import { useMessageIdentity } from '@/composables/useMessageIdentity'
import MessageContent from '@/components/chat/MessageContent.vue'
import MessageActions from '@/components/chat/MessageActions.vue'
import Icon from '@/components/ui/Icon.vue'
import MessageSources from '@/components/chat/MessageSources.vue'
import MessageStatus from '@/components/chat/MessageStatus.vue'
const props = defineProps<{ messages: Message[] }>()
const { messageIdentity } = useMessageIdentity()
const selected = ref('')
const expanded = ref(false)
const bodyId = useId()
const toggle = ref<HTMLButtonElement>()
function collapseFromEnd() {
  expanded.value = false
  toggle.value?.focus({ preventScroll: true })
}
const current = computed(() => props.messages.find(m => m.id === selected.value) || props.messages[0])
const index = computed(() => props.messages.findIndex(m => m.id === current.value?.id))
function move(delta: number) { const next = props.messages[index.value + delta]; if (next) { selected.value = next.id; expanded.value = false } }
</script>
<template>
  <div class="proposal-workbench message-shell">
    <div class="proposal-tabs" aria-label="选择模型提案">
      <button v-for="message in messages" :key="message.id" :aria-pressed="current?.id === message.id" :class="{ active: current?.id === message.id }" @click="selected = message.id; expanded = false"><img v-if="messageIdentity(message).logo" :src="messageIdentity(message).logo!" alt="" /><Icon v-else name="model" :size="15" />{{ messageIdentity(message).name }}<MessageStatus :message="message" compact /></button>
    </div>
    <MessageStatus :message="current" />
    <MessageSources :message="current" />
    <div class="proposal-surface">
      <button ref="toggle" type="button" class="expand-proposal" :aria-expanded="expanded" :aria-controls="bodyId" @click="expanded = !expanded">{{ expanded ? '收起' : '展开完整回答' }}<Icon :name="expanded ? 'chevron-down' : 'expand'" :size="13" /></button>
      <div :id="bodyId" class="proposal-body" :class="{ expanded }" tabindex="0" aria-label="模型回答内容"><MessageContent :message="current" fallback="等待模型回答…" /></div>
      <button v-if="expanded" type="button" class="collapse-proposal" aria-expanded="true" :aria-controls="bodyId" @click="collapseFromEnd">收起本条回答<Icon name="chevron-down" :size="13" /></button>
    </div>
    <div class="proposal-footer"><div class="branch-navigation"><button class="icon-button" aria-label="上一个模型的回答" :disabled="index <= 0" @click="move(-1)"><Icon name="chevron-right" :size="13" class="previous" /></button><span>{{ index + 1 }} / {{ messages.length }}</span><button class="icon-button" aria-label="下一个模型的回答" :disabled="index >= messages.length - 1" @click="move(1)"><Icon name="chevron-right" :size="13" /></button></div><MessageActions :content="current?.content || ''" :created-at="current?.created_at" /></div>
  </div>
</template>
<style scoped>
.proposal-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
.proposal-tabs button { display: flex; align-items: center; gap: 6px; border: 1px solid transparent; background: transparent; border-radius: 999px; padding: 7px 10px; color: var(--gray-600); font-size: var(--font-size-meta); }
.proposal-tabs button:hover { background: var(--gray-50); }
.proposal-tabs button.active { background: var(--gray-50); border-color: var(--gray-200); color: var(--gray-950); }
.proposal-tabs img { width: 16px; height: 16px; object-fit: contain; }
.proposal-surface { background: var(--gray-100); border-radius: 16px 16px 16px 5px; overflow: hidden; }
.proposal-body { padding: 18px 20px; font-size: var(--font-size-reading); max-height: 290px; overflow-y: auto; overscroll-behavior: contain; line-height: 1.8; }
.proposal-body.expanded { max-height: none; }
.expand-proposal, .collapse-proposal { display: flex; align-items: center; justify-content: center; gap: 6px; padding: 10px 20px; width: 100%; background: transparent; border: 0; color: var(--gray-600); font-size: var(--font-size-meta); }
.expand-proposal { border-bottom: 1px solid var(--gray-200); }
.collapse-proposal { border-top: 1px solid var(--gray-200); }
.expand-proposal[aria-expanded=true] :deep(svg), .collapse-proposal :deep(svg) { transform: rotate(180deg); }
.proposal-footer { display: flex; align-items: center; justify-content: space-between; min-height: 36px; }
.branch-navigation { display: flex; gap: 3px; align-items: center; font-size: var(--font-size-meta); color: var(--gray-600); font-variant-numeric: tabular-nums; }
.previous { transform: rotate(180deg); }.branch-navigation .icon-button { width: 25px; height: 25px; }
@media(max-width:767px) { .proposal-body { padding: 15px; } .proposal-tabs { gap: 3px; } }
</style>
