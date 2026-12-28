<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import type { Message } from '@/types'
import { useDiscussionStream } from '@/composables/useDiscussionStream'
import { useMessageIdentity } from '@/composables/useMessageIdentity'
import Icon from '@/components/ui/Icon.vue'

const props = defineProps<{ proposals: Message[]; debates: Message[] }>()
const { messageIdentity } = useMessageIdentity()
const { inputText, isStreaming, isSwitchingSession } = useDiscussionStream()
const open = ref(false)

// Source numbers belong to the original message. Don't turn a raw source ID into
// a seemingly verified citation in a different excerpt.
function excerpt(text: string) {
  return text.replace(/\[[WDMH][a-f0-9]{12}\]/g, '').trim()
}
function groupQuestions(items: { key: string; model: string; text: string }[]) {
  const questions = new Map<string, { key: string; reviewers: Set<string>; text: string }>()
  for (const { key, model, text } of items) {
    const existing = questions.get(text)
    if (existing) existing.reviewers.add(model)
    else questions.set(text, { key, reviewers: new Set([model]), text })
  }
  return [...questions.values()].map(({ key, reviewers, text }) => ({ key, model: [...reviewers].join('、'), text }))
}

const threads = computed(() => props.proposals.flatMap(proposal => {
  const claims = proposal.metadata?.discussion?.claims
  if (!Array.isArray(claims)) return []
  const reviews = props.debates.filter(message =>
    message.metadata?.run_id === proposal.metadata?.run_id && message.metadata?.status === 'complete')
  return claims.flatMap(claim => {
    const links = (kind: 'challenges' | 'responses') => reviews.flatMap(message => {
      const items = message.metadata?.discussion?.[kind]
      if (!Array.isArray(items)) return []
      return items.filter(item => item.claim_id === claim.id && item.proposal_message_id === proposal.id
        && item.author_id === proposal.model_id && (kind === 'responses') === (message.model_id === proposal.model_id))
        .map(item => ({ ...item, text: excerpt(item.text), model: messageIdentity(message).name, key: message.id }))
    })
    const challenges = groupQuestions(links('challenges'))
    if (!challenges.length) return []
    const response = links('responses')[0]
    const pending = !response || response.disposition === '待核实'
    return [{ id: claim.id, claim: excerpt(claim.text), author: messageIdentity(proposal).name,
      challenges, response, pending }]
  })
}).sort((a, b) => Number(b.pending) - Number(a.pending)))

async function ask(claim: string, objection: string) {
  const question = `请重新检验这个判断「${claim}」。有人提出「${objection}」。请核对依据，说明这是否改变原建议，以及还要确认什么。`
  if (!inputText.value.includes(question)) inputText.value += (inputText.value.trim() ? '\n\n' : '') + question
  await nextTick()
  const textarea = document.querySelector<HTMLTextAreaElement>('#message-input')
  textarea?.focus()
  textarea?.setSelectionRange(inputText.value.length, inputText.value.length)
}
</script>

<template>
  <div v-if="threads.length" class="review-threads">
    <button type="button" class="threads-trigger" :aria-expanded="open" @click="open = !open">
      <Icon name="branches" :size="15" />{{ open ? '收起' : '查看' }} {{ threads.length }} 项质疑与回应<Icon name="chevron-down" :size="13" />
    </button>
    <div v-if="open" class="thread-list">
      <article v-for="item in threads" :key="item.id" class="thread">
        <header><strong>{{ item.author }} 的判断</strong><span>{{ item.response?.disposition || '未回应' }}</span></header>
        <p>{{ item.claim }}</p>
        <div v-for="(challenge, index) in item.challenges" :key="challenge.key + index" class="thread-detail">
          <strong>{{ challenge.model }} 的质疑</strong>
          <p>{{ challenge.text }}</p>
          <button type="button" :disabled="isStreaming || isSwitchingSession" title="添加到输入框，确认后再发送"
            @click="ask(item.claim, challenge.text)">追问这一点<Icon name="arrow-up-right" :size="12" /></button>
        </div>
        <div v-if="item.response" class="thread-detail">
          <strong>{{ item.author }} 的回应</strong>
          <p>{{ item.response.text }}</p>
        </div>
      </article>
    </div>
  </div>
</template>

<style scoped>
.review-threads { min-width: 0; width: 100%; }
button, header { display: flex; align-items: center; gap: 7px; }
button { padding: 6px 0; background: none; border: 0; color: var(--text-secondary); font-size: var(--font-size-ui); }
button:hover { color: var(--text-primary); }
.threads-trigger[aria-expanded=true] :last-child { transform: rotate(180deg); }
.thread-list { display: grid; gap: 10px; margin-top: 8px; }
.thread { border: 1px solid var(--border-color-light); border-radius: 12px; padding: 14px 16px; font-size: var(--font-size-reading); line-height: 1.7; overflow-wrap: anywhere; }
header { justify-content: space-between; }
strong, header span, .thread-detail button { font-size: var(--font-size-meta); font-weight: 500; color: var(--text-secondary); }
header span { flex: none; padding: 2px 7px; border-radius: 6px; background: var(--gray-100); }
p { margin-top: 4px; }
.thread-detail { border-left: 2px solid var(--gray-200); padding-left: 14px; margin-top: 12px; }
.thread-detail button:hover { text-decoration: underline; }
</style>
