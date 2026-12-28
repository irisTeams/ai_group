<script setup lang="ts">
import { computed } from 'vue'
import type { Message } from '@/types'
import StatusRing from '@/components/ui/StatusRing.vue'

const props = defineProps<{ message?: Message; compact?: boolean }>()
const state = computed(() => {
  const status = props.message?.metadata?.status
  const finishReason = props.message?.metadata?.finish_reason
  const code = props.message?.metadata?.error_code
  const labels: Record<string, string> = { budget_exceeded: '预算跳过', context_limit: '输入超限', timeout: '请求超时',
    authentication: '密钥无效', permission: '没有权限', quota: '额度不足', rate_limit: '服务限流', connection: '连接失败',
    reasoning_only: '未生成正文', empty_response: '返回为空', stream_interrupted: '响应中断', model_not_found: '模型不存在',
    request_rejected: '参数不兼容', upstream: '服务异常', unexpected: '响应处理异常', file_reading: '文件阅读未完成' }
  if (status === 'failed' && code && labels[code]) return { status: code === 'budget_exceeded' ? 'blocked' : status,
    label: labels[code], detail: props.message?.metadata?.error || '本次未完成，已保留可用内容。' }
  if (status === 'failed' && finishReason === 'content_filter') return { status, label: '服务商中止', detail: '内容审核中止了输出，已返回的内容未用于后续分析。' }
  if (status === 'failed' && finishReason === 'length') return { status, label: '输出未完成', detail: '已达单次输出上限，本条未用于后续分析。可在讨论预算中调高上限。' }
  if (status === 'failed') return { status, label: '生成失败', detail: '本条未完成，未用于后续分析。' }
  if (status === 'cancelled') return { status, label: '已停止', detail: props.message?.content.trim() ? '已保留停止前的内容。' : '' }
  if (status === 'interrupted') return { status, label: '已中断', detail: '服务已重启，可继续提问。' }
  return null
})
</script>

<template>
  <span v-if="state" class="message-status" :class="{ compact }" :data-status="state.status" :role="compact ? undefined : 'status'">
    <span class="message-status-label"><StatusRing :status="state.status" />{{ state.label }}</span>
    <span v-if="!compact && state.detail && state.detail !== message?.content" class="message-status-detail">{{ state.detail }}</span>
  </span>
</template>

<style scoped>
.message-status { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 9px; margin: 10px 0 12px; font-size: var(--font-size-meta); line-height: 1.6; color: var(--text-secondary); }
.message-status-label { display: inline-flex; align-items: center; gap: 5px; padding: 3px 7px; border: 1px solid var(--border-color); border-radius: 6px; background: var(--bg-primary); white-space: nowrap; }
.message-status-label .status-ring { width: 14px; height: 14px; flex-basis: 14px; }
.message-status[data-status='failed'] .message-status-label { color: var(--color-danger); }
.message-status-detail { color: var(--text-secondary); }
.message-status.compact { display: inline-flex; margin: 0; font-size: var(--font-size-caption); }
.compact .message-status-label { padding: 1px 5px; }
</style>
