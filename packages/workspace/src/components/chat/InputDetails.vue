<script setup lang="ts">
import { computed } from 'vue'
import type { MessageContext } from '@/types'
import SettingsFormDialog from '@/components/ui/SettingsFormDialog.vue'

const props = defineProps<{ input: MessageContext }>()
defineEmits<{ close: [] }>()
const format = (n?: number) => n?.toLocaleString('zh-CN') ?? '—'
const summarized = computed(() => {
  const rounds = props.input.summarized_history_rounds || []
  const labels: string[] = []
  for (let pos = 0; pos < rounds.length; pos++) {
    const first = rounds[pos]!
    while (rounds[pos + 1] === rounds[pos]! + 1) pos++
    labels.push(first === rounds[pos] ? String(first) : first + '–' + rounds[pos])
  }
  return labels.join('、')
})
</script>

<template>
  <SettingsFormDialog title="本次参考范围" width="440px" @close="$emit('close')">
    <section class="input-details">
      <p v-if="summarized">第 {{ summarized }} 轮使用了摘要，原文仍保留在会话中。</p>
      <p v-else-if="input.compressed_history_messages">{{ input.compressed_history_messages }} 条历史消息使用了节选，原文仍保留在会话中。</p>
      <p v-if="input.omitted_history_messages">{{ format(input.omitted_history_messages) }} 条历史消息未发送给模型。</p>
      <p v-if="input.omitted_history_images">{{ input.omitted_history_images }} 张历史图片未发送给模型。</p>
      <p v-if="input.omitted_history_documents">{{ input.omitted_history_documents }} 份历史文档未重读。需要引用时，请在问题中写出文件名。</p>
      <p v-if="input.compressed_discussion_sections">讨论中有 {{ input.compressed_discussion_sections }} 段发言未完整发送。</p>
      <dl v-if="input.context_window">
        <dt>上下文上限</dt><dd>{{ format(input.context_window) }} Token</dd>
        <dt>预计输入</dt><dd>{{ format(input.estimated_input_tokens) }}</dd>
        <template v-if="input.history_input_tokens != null"><dt>其中历史对话</dt><dd>{{ format(input.history_input_tokens) }}</dd></template>
        <dt v-if="input.reserved_output_tokens">预留回答空间</dt><dd v-if="input.reserved_output_tokens">{{ format(input.reserved_output_tokens) }}</dd>
      </dl>
    </section>
  </SettingsFormDialog>
</template>

<style scoped>
.input-details { font-size: var(--font-size-body); color: var(--text-secondary); line-height: 1.8; }
p { max-height: 9em; overflow: auto; overflow-wrap: anywhere; }
p + p { margin-top: 6px; }
dl { margin-top: 18px; padding-top: 14px; border-top: 1px solid var(--border-color-light); display: grid; grid-template-columns: 1fr auto; gap: 6px 10px; font-size: var(--font-size-ui); }
dt { color: var(--text-tertiary); }
dd { font-variant-numeric: tabular-nums; text-align: right; }
</style>
