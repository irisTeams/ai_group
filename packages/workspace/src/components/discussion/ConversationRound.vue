<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Message } from '@/types'
import RunProgress from '@/components/discussion/RunProgress.vue'
import { useMessageIdentity } from '@/composables/useMessageIdentity'
import UserMessage from '@/components/chat/UserMessage.vue'
import MessageActions from '@/components/chat/MessageActions.vue'
import ProposalLayer from '@/components/discussion/ProposalLayer.vue'
import DebateLayer from '@/components/discussion/DebateLayer.vue'
import { useResearch } from '@/composables/useResearch'
import ReviewThreads from '@/components/discussion/ReviewThreads.vue'
import AggregationLayer from '@/components/discussion/AggregationLayer.vue'
import MessageContent from '@/components/chat/MessageContent.vue'
import Icon from '@/components/ui/Icon.vue'
import ResearchPanel from '@/components/research/ResearchPanel.vue'
import MessageSources from '@/components/chat/MessageSources.vue'
import MessageStatus from '@/components/chat/MessageStatus.vue'

const props = defineProps<{ messages: Message[]; round: number; showRule: boolean; displayRound?: number; editableMessageId?: string; preserveOrder?: boolean; active?: boolean }>()
const { messageIdentity } = useMessageIdentity()
const users = computed(() => props.messages.filter(message => message.type === 'user'))
const chats = computed(() => props.messages.filter(message => message.type === 'ai' && message.phase === 'chat'))
const proposals = computed(() => props.messages.filter(message => message.type === 'ai' && message.phase === 'proposal'))
const debates = computed(() => props.messages.filter(message => message.type === 'ai' && message.phase === 'debate'))
const answer = computed(() => props.messages.find(message => message.phase === 'aggregation'))
const { runByRound } = useResearch()
const showProcess = ref(false)
const compare = ref(false)
const finished = computed(() => answer.value?.metadata?.status === 'complete'
  && runByRound.value.get(props.round)?.status === 'done')
const countReviews = computed(() => debates.value.filter(item => item.metadata?.discussion?.kind !== 'response').length)
const showDetails = computed(() => !finished.value || showProcess.value || compare.value)
// A reader who scrolled into a live round can finish reading it in place.
// Opening a saved round still starts with the recommendation.
watch(() => props.preserveOrder && finished.value, preserve => {
  if (preserve) showProcess.value = true
})
const sections = computed(() => {
  const run = runByRound.value.get(props.round)
  return !props.preserveOrder && (finished.value || run?.mode === 'single')
    ? ['answer', 'process', 'research'] : ['research', 'process', 'answer']
})
</script>

<template>
  <section class="conversation-round" :data-round="round" :aria-label="`第 ${displayRound ?? round} 轮`">
    <div v-if="showRule" class="round-rule"><span>第 {{ displayRound ?? round }} 轮</span></div>
    <UserMessage v-for="message in users" :key="message.id" :message="message" :editable="message.id === editableMessageId" />
    <template v-for="section in sections" :key="section">
      <ResearchPanel v-if="section === 'research'" :round="round" />
      <template v-else-if="section === 'answer'">
        <article v-for="message in chats" :key="message.id" class="text-answer message-shell">
          <div class="answer-author">
            <span class="answer-avatar"><img v-if="messageIdentity(message).logo" :src="messageIdentity(message).logo!" alt="" /><Icon v-else name="model" :size="18" /></span>
            <strong>{{ messageIdentity(message).name }}</strong>
            <RunProgress v-if="active && message === chats.at(-1)" compact />
            <span v-else>回答</span>
          </div>
          <MessageStatus :message="message" />
          <div class="assistant-bubble"><MessageContent :message="message" :fallback="active ? '正在思考…' : '未生成回答。可以发送消息重试。'" /></div>
          <MessageSources :message="message" />
          <MessageActions :content="message.content" :created-at="message.created_at" />
        </article>
        <template v-if="answer">
          <AggregationLayer :message="answer" />
          <ReviewThreads v-if="answer.metadata?.status === 'complete'" :proposals="proposals" :debates="debates" />
        </template>
      </template>
      <template v-else>
        <div v-if="finished && proposals.length" class="process-bar">
          <button type="button" class="process-toggle" :aria-expanded="showDetails" @click="showProcess = !showDetails; compare = false">
            <Icon name="discussion" :size="16" />
            <strong>{{ showDetails ? '收起讨论过程' : '查看讨论过程' }}</strong>
            <span>{{ proposals.length }} 份分析 · {{ countReviews }} 条审阅</span>
            <Icon name="chevron-down" :size="13" />
          </button>
          <button v-if="proposals.length > 1" type="button" :aria-pressed="compare" @click="compare = !compare">
            <Icon name="compare" :size="15" />{{ compare ? '退出对比' : '并排对比' }}
          </button>
        </div>
        <template v-if="showDetails && proposals.length">
          <h2 class="phase-heading"><Icon name="branches" :size="15" />独立回答<small>{{ proposals.length }} 个模型</small></h2>
          <div v-if="compare" class="model-comparison">
            <article v-for="message in proposals" :key="message.id" class="comparison-item">
              <h3>{{ messageIdentity(message).name }}</h3>
              <MessageStatus :message="message" />
              <MessageContent :message="message" />
              <MessageSources :message="message" />
              <MessageActions :content="message.content" :created-at="message.created_at" />
            </article>
          </div>
          <ProposalLayer v-else :messages="proposals" @focusin="showProcess = true" />
        </template>
        <template v-if="showDetails && debates.length">
          <h2 class="phase-heading"><Icon name="debate" :size="15" />交叉审阅</h2>
          <div class="debates" @focusin="showProcess = true">
            <DebateLayer v-for="message in debates" :key="message.id" :message="message" :keep-open="preserveOrder" />
          </div>
        </template>
      </template>
    </template>
    <RunProgress v-if="active && !chats.length" />
  </section>
</template>

<style scoped>
.conversation-round { padding-bottom: 20px; }
.round-rule { display: flex; align-items: center; gap: 12px; margin: 20px 0 35px; font-size: var(--font-size-caption); color: var(--text-muted); }
.round-rule::after { content: ''; flex: 1; height: 1px; background: var(--border-color-light); }
.text-answer { padding: 10px 0; font-size: var(--font-size-reading); line-height: 1.9; }
.answer-author { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; font-size: var(--font-size-ui); }
.answer-author strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
.answer-author > span:last-child { color: var(--text-muted); font-size: var(--font-size-meta); }
.answer-avatar { flex-shrink: 0; width: 28px; height: 28px; display: grid; place-items: center; border: 1px solid var(--border-color); border-radius: 7px; background: var(--gray-0); }
.answer-avatar img { width: 19px; height: 19px; object-fit: contain; }
.phase-heading { display: flex; align-items: center; gap: 10px; margin: 28px 0 16px; font-size: var(--font-size-body); font-weight: 550; }
.phase-heading small { font-size: var(--font-size-meta); font-weight: 400; color: var(--text-tertiary); margin-left: auto; }
.debates { padding: 0; }
.process-bar { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 2px 12px; margin: 14px 0 0; padding: 6px 12px; border-radius: 10px; border: 1px solid var(--border-color-light); }
.process-bar button { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; min-height: 32px; background: transparent; border: 0; color: var(--text-secondary); font-size: var(--font-size-ui); }
.process-bar button:hover, .process-bar button[aria-pressed=true] { color: var(--text-primary); }
.process-toggle strong { font-weight: 500; }
.process-toggle span { font-size: var(--font-size-meta); color: var(--text-tertiary); }
.process-toggle[aria-expanded=true] :last-child { transform: rotate(180deg); }
.model-comparison { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.comparison-item { min-width: 0; padding: 15px; border: 1px solid var(--border-color); border-radius: 12px; font-size: var(--font-size-reading); line-height: 1.85; overflow-wrap: anywhere; }
.comparison-item h3 { margin: 0 0 12px; font-size: var(--font-size-body); font-weight: 550; }
@media(max-width:767px) { .model-comparison { grid-template-columns: 1fr; } .comparison-item { max-height: 50dvh; overflow-y: auto; } }
.assistant-bubble { background: var(--gray-100); padding: 15px 18px; border-radius: 16px 16px 16px 5px; }
@media(max-width:767px) { .phase-heading { flex-wrap: wrap; } .phase-heading small { font-size: var(--font-size-caption); } }
</style>
