<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { api } from '@/api'
import type { ResearchRun } from '@/types'
import { useResearch } from '@/composables/useResearch'
import { useSessions } from '@/composables/useSessions'
import { useMessageIdentity } from '@/composables/useMessageIdentity'
import Icon from '@/components/ui/Icon.vue'

const props = defineProps<{ run: ResearchRun }>()
const { updateUsage } = useResearch()
const { activeSessionId } = useSessions()
const { identity } = useMessageIdentity()
const usage = computed(() => props.run.stats.usage)
const busy = ref(false)
const expanded = ref(false)
const error = ref('')
let timer: ReturnType<typeof setTimeout> | undefined
let polls = 0
let mounted = true
const phases: Record<string, string> = { proposal: '独立分析', review: '交叉审阅', response: '回应质疑', aggregation: '汇总', chat: '回答', search_plan: '检索计划', web_search: '搜索', session_title: '会话标题', memory_extract: '记忆提取', file_reading: '文件阅读' }
const statuses: Record<string, string> = { running: '进行中', complete: '已完成', empty: '无结果', failed: '未完成', cancelled: '已停止', interrupted: '已中断', blocked: '未发起', unreported: '用量未返回' }
const number = (value: number | null) => value === null ? '未返回' : value.toLocaleString('zh-CN')
async function refresh() {
  const sessionId = activeSessionId.value
  if (!sessionId || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const snapshot = await api.getResearchSnapshot(sessionId)
    if (!mounted || activeSessionId.value !== sessionId) return
    const received = snapshot.runs.find(item => item.id === props.run.id)?.stats.usage
    // A stats refresh cannot replace messages, sources or a newer run.
    if (received) updateUsage(props.run.id, received)
  } catch { if (mounted) error.value = '用量暂未同步，请稍后刷新。' }
  finally { busy.value = false; schedule() }
}
function schedule() {
  clearTimeout(timer)
  if (mounted && usage.value?.running_calls && !['queued', 'running', 'cancelling'].includes(props.run.status) && polls < 10) {
    timer = setTimeout(() => { polls++; void refresh() }, 2000)
  }
}
watch(() => [props.run.status, usage.value?.running_calls], schedule, { immediate: true })
onUnmounted(() => { mounted = false; clearTimeout(timer) })
</script>
<template>
  <details v-if="usage" class="run-usage" @toggle="expanded = ($event.target as HTMLDetailsElement).open">
    <summary><Icon name="info" :size="15" /><strong>本轮用量</strong><span>{{ usage.model_calls }} 次模型调用 · {{ usage.search_calls }} 次搜索</span><Icon name="chevron-down" :size="14" /></summary>
    <div v-if="expanded" class="usage-body">
      <dl class="usage-totals"><div><dt>服务商已报告 Token</dt><dd>{{ number(usage.reported_input_tokens + usage.reported_output_tokens) }}</dd></div><div><dt>用量（含预留）</dt><dd>{{ number(usage.accounted_tokens) }} / {{ usage.limits.enforce_limits === false ? '不限' : number(usage.limits.max_total_tokens) }}</dd></div><div><dt>调用上限</dt><dd>{{ usage.model_calls }} / {{ usage.limits.enforce_limits === false ? '不限' : usage.limits.max_model_calls }}</dd></div></dl>
      <p v-if="usage.unreported_model_calls">{{ usage.unreported_model_calls }} 次调用暂按估算用量计算。</p>
      <p v-if="usage.blocked_calls" class="usage-notice">{{ usage.blocked_calls }} 次调用已跳过，原因见下表。</p>
      <p v-if="usage.overrun_tokens" class="usage-notice">实际用量高于预估，已停止超预算的调用。</p>
      <div class="usage-table-wrap"><table><thead><tr><th>模型 / 阶段</th><th>状态</th><th>输入 / 输出 Token</th><th>耗时</th></tr></thead><tbody><tr v-for="call in usage.calls" :key="call.id"><td><strong>{{ identity(call.model_id, run.id).name }}</strong><small>{{ phases[call.phase] || call.phase }}</small></td><td>{{ statuses[call.status] || call.status }}<small v-if="call.reason">{{ call.reason }}</small></td><td>{{ call.kind === 'search' || call.status === 'blocked' ? '—' : `${number(call.input_tokens)} / ${number(call.output_tokens)}` }}<small v-if="call.reserved_tokens">预留 {{ number(call.reserved_tokens) }}</small></td><td>{{ call.elapsed_ms === null ? '—' : `${(call.elapsed_ms / 1000).toFixed(1)} 秒` }}</td></tr></tbody></table></div>
      <footer><p v-if="error" role="alert">{{ error }}</p><p v-else>统计包含本轮自动任务。Token 用量不等同于费用。</p><button type="button" :disabled="busy" @click="refresh">{{ busy ? '正在刷新…' : '刷新用量' }}</button></footer>
    </div>
  </details>
</template>
<style scoped>
.run-usage { margin-top: 12px; border: 1px solid var(--border-color); border-radius: 10px; }
summary { display: flex; align-items: center; gap: 9px; padding: 13px 15px; list-style: none; cursor: pointer; color: var(--text-secondary); }
summary::-webkit-details-marker { display: none; }
summary strong { font-size: var(--font-size-ui); font-weight: 550; }
summary span { font-size: var(--font-size-meta); color: var(--text-tertiary); }
summary > :last-child { margin-left: auto; }
.usage-body { padding: 4px 16px 16px; }
.usage-body p { color: var(--text-tertiary); font-size: var(--font-size-meta); line-height: 1.8; margin: 10px 0; }
.usage-totals { display: flex; flex-wrap: wrap; gap: 20px; padding: 12px 0; }
dt { color: var(--text-tertiary); font-size: var(--font-size-meta); }
dd { margin: 7px 0 0; font-size: var(--font-size-reading); color: var(--text-primary); font-variant-numeric: tabular-nums; }
.usage-table-wrap { max-width: 100%; overflow-x: auto; margin-top: 12px; }
table { width: 100%; border-collapse: collapse; font-size: var(--font-size-meta); text-align: left; }
th { color: var(--text-tertiary); font-weight: 500; }
th, td { border-bottom: 1px solid var(--border-color); padding: 10px 6px; vertical-align: top; }
td { color: var(--text-secondary); overflow-wrap: anywhere; }
td strong { font-weight: 500; }
td small { display: block; color: var(--text-tertiary); margin-top: 5px; line-height: 1.7; }
.usage-body .usage-notice { color: var(--tint-876636); }
footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 10px; }
footer button { flex-shrink: 0; border: 0; background: none; color: var(--text-secondary); font-size: var(--font-size-meta); text-decoration: underline; text-underline-offset: 3px; }
@media(max-width:767px) { .usage-body { padding: 4px 12px 12px; } th, td { padding: 9px 4px; } summary { flex-wrap: wrap; } }
</style>
