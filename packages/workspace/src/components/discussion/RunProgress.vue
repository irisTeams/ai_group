<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { useDiscussion } from '@/composables/useDiscussion'
import { useResearch } from '@/composables/useResearch'

defineProps<{ compact?: boolean }>()
const { phase, streamStatus } = useDiscussion()
const { runs } = useResearch()
const now = ref(Date.now())
// Keep the elapsed-time clock isolated from the message list and Markdown.
const timer = setInterval(() => { now.value = Date.now() }, 1000)
onUnmounted(() => clearInterval(timer))
const run = computed(() => runs.value.reduce<(typeof runs.value)[number] | undefined>((latest, item) => !latest || item.round > latest.round ? item : latest, undefined))
const documents = computed(() => run.value?.stats.reading?.documents.filter(item => item.status === 'running') || [])
const elapsed = computed(() => {
  const started = Date.parse(run.value?.created_at || '')
  if (!Number.isFinite(started)) return ''
  const seconds = Math.max(0, Math.floor((now.value - started) / 1000))
  return seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`
})
const label = computed(() => {
  if (streamStatus.value === 'reconnecting') return '连接中断，正在恢复进度…'
  if (run.value?.status === 'cancelling') return '正在停止，已完成的内容会保留…'
  if (documents.value.length) return '正在准备附件资料…'
  if (run.value?.stats.usage?.calls.some(call => call.phase === 'file_reading' && call.status === 'running')) return '正在整理附件资料…'
  return phase.value === 'proposal' ? '模型正在独立分析…' : phase.value === 'debate' ? '正在交叉审阅与回应…'
    : phase.value === 'aggregation' ? '正在整理最终答案…' : '正在生成回答…'
})
const stages = { text: '读取文字', visual: '识别页面', summary: '整理分段' }
</script>

<template>
  <div class="stream-progress" :class="{ compact }">
    <div class="progress-line"><span class="ai-dots" aria-hidden="true"><i /><i /><i /></span><span role="status">{{ compact && label === '正在生成回答…' ? '生成中' : label }}</span><time aria-live="off">{{ elapsed }}</time></div>
    <div v-for="item in documents" :key="item.id" class="file-progress" role="status">
      <span class="file-name" :title="item.name">{{ item.name }}</span><span>{{ stages[item.stage] }}{{ item.total ? ` ${item.completed} / ${item.total}` : '' }}</span><span v-if="item.cached">复用 {{ item.cached }} 项</span>
    </div>
  </div>
</template>

<style scoped>
.stream-progress { padding: 24px 0; color: var(--text-tertiary); font-size: var(--font-size-ui); line-height: 1.8; }
.progress-line, .file-progress { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.stream-progress.compact { flex: 1; min-width: 0; padding: 0; font-size: var(--font-size-meta); }
.compact .progress-line { gap: 6px; }
.compact .ai-dots { display: none; }
time { margin-left: auto; font-size: var(--font-size-meta); font-variant-numeric: tabular-nums; }
.file-progress { margin-top: 6px; padding-left: 28px; font-size: var(--font-size-meta); }
.file-name { max-width: min(380px, 60vw); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-secondary); }
</style>
