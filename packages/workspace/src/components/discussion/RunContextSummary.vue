<script setup lang="ts">
import { computed } from 'vue'
import { useProjects } from '@/composables/useProjects'
import type { ResearchRun } from '@/types'
import type { ContextChange } from '@/types/projects'
import { useDiscussion } from '@/composables/useDiscussion'
const props = defineProps<{ run: ResearchRun }>()
const { switchSession, setSidebarTab } = useDiscussion()
const fieldLabels: Record<string, string> = { goal: '目标', background: '背景', constraints: '限制条件', options: '选项', unknowns: '待确认信息', deadline: '期限' }
const recordFields: Record<string, string> = { title: '名称', choice: '选择', rationale: '理由', alternatives: '备选方案', objections: '风险与异议', review_condition: '复盘条件', review_date: '复盘日期', status: '状态', progress: '进展', due_date: '截止日期' }
const statusLabels: Record<string, string> = { todo: '未开始', doing: '进行中', done: '已完成', dropped: '已取消', active: '生效中', revisit: '待复盘', completed: '已完成' }
function describeChange(change: ContextChange) {
  if (change.type === 'project') return `${fieldLabels[change.field || ''] || change.field}：${change.before || '未记录'} → ${change.after || '已清空'}`
  if (change.type === 'decision' || change.type === 'milestone') {
    const kind = change.type === 'decision' ? '决策' : '里程碑'
    if (change.change === 'removed') return `一项${kind}已移出本轮背景`
    const name = `${kind}：${change.topic || '未命名'}`
    if (change.change === 'added') return `${name}已新增`
    const before = change.field === 'status' ? statusLabels[change.before || ''] || change.before : change.before
    const after = change.field === 'status' ? statusLabels[change.after || ''] || change.after : change.after
    return `${name} · ${recordFields[change.field || ''] || change.field}：${before || '未记录'} → ${after || '已清空'}`
  }
  return `${change.topic || '一条记忆'}${change.change === 'removed' ? '已移除或失效' : change.change === 'added' ? '已新增' : '已更新'}`
}
async function openHistory(id: string) {
  await switchSession(id)
  setSidebarTab('sessions')
}
const { openMemoryBoard } = useProjects()
const snapshot = computed(() => props.run.context_snapshot)
const hasContext = computed(() => snapshot.value.memory_enabled && (
  snapshot.value.project || snapshot.value.core_memories?.length || snapshot.value.decisions?.length ||
  snapshot.value.history?.length || snapshot.value.memory_selection?.omitted))
const scope = computed(() => snapshot.value.project?.id || 'personal')
</script>

<template>
  <details v-if="hasContext" class="run-context-summary">
    <summary>本轮使用的背景
      <span>{{ snapshot.project?.name || '个人记忆' }}{{ snapshot.project ? ' · v' + snapshot.project.version : '' }}</span>
      <span v-if="snapshot.core_memories?.length">{{ snapshot.core_memories.length }} 条记忆</span>
    </summary>
    <div class="context-body">
      <p class="context-explainer">这是本轮开始时的快照，后续编辑会在新一轮生效。</p>
      <p v-if="snapshot.memory_selection?.omitted" class="context-explainer">
        为给讨论保留空间，另有 {{ snapshot.memory_selection.omitted }} 条记忆未带入。已优先保留限制条件和相关信息。
      </p>
      <p v-if="snapshot.memory_selection?.shadowed" class="context-explainer">
        {{ snapshot.memory_selection.shadowed }} 条个人记忆与此项目同主题，本轮使用了项目记录。
      </p>
      <dl v-if="snapshot.project">
        <template v-for="(value, key) in snapshot.project.profile" :key="key">
          <template v-if="value"><dt>{{ fieldLabels[key] || key }}</dt><dd>{{ value }}</dd></template>
        </template>
      </dl>
      <ul v-if="snapshot.core_memories?.length">
        <li v-for="item in snapshot.core_memories" :key="item.id">
          <strong>{{ item.topic }}</strong>
          <small>{{ item.scope_key === 'personal' ? '个人' : '项目' }} · v{{ item.version }}</small>
          <p>{{ item.content }}</p>
        </li>
      </ul>
      <ul v-if="snapshot.decisions?.length">
        <li v-for="item in snapshot.decisions" :key="item.id">
          <strong>{{ item.title }}</strong><small>决策 · v{{ item.version }}</small>
          <p>{{ item.choice }}</p>
        </li>
      </ul>
      <div v-if="snapshot.changes?.length" class="context-changes">
        <strong>与上次使用的背景相比</strong>
        <p v-for="(change, index) in snapshot.changes" :key="index">{{ describeChange(change) }}</p>
      </div>
      <details v-if="snapshot.history?.length" class="history-sources">
        <summary>{{ snapshot.history.length }} 条历史片段</summary>
        <article v-for="item in snapshot.history" :key="item.message_id">
          <button type="button" @click="openHistory(item.session_id)">
            {{ item.role === 'user' ? '用户消息' : '历史模型意见' }} · 第 {{ item.round }} 轮 ↗
          </button>
          <p>{{ item.content }}</p>
        </article>
      </details>
      <div class="manage-actions">
        <button v-if="snapshot.project" type="button" @click="openMemoryBoard(scope)">管理项目记忆</button>
        <button v-if="!snapshot.project || snapshot.project.include_personal" type="button" @click="openMemoryBoard()">管理个人记忆</button>
      </div>
    </div>
  </details>
  <p v-if="run.stats.memory_extraction === 'extracting' || run.stats.memory_extraction === 'running'" class="memory-status">
    正在提取并记录长期记忆…
  </p>
  <p v-else-if="Number(run.stats.memory_saved) > 0" class="memory-status">
    已自动记录 {{ run.stats.memory_saved }} 条记忆
    <button type="button" @click="openMemoryBoard(scope)">{{ snapshot.project ? '管理项目记忆' : '管理个人记忆' }}</button>
  </p>
  <p v-else-if="Number(run.stats.memory_candidates) > 0" class="memory-status">
    新增 {{ run.stats.memory_candidates }} 条待确认记忆
    <button type="button" @click="openMemoryBoard(scope)">{{ snapshot.project ? '管理项目记忆' : '管理个人记忆' }}</button>
  </p>
  <p v-else-if="run.status === 'done' && snapshot.memory_request && !run.stats.memory_error" class="memory-status">
    <template v-if="snapshot.memory_request === 'forget'">请在记忆管理中确认遗忘。</template>
    <template v-else-if="!snapshot.memory_enabled">本轮记忆已关闭，没有自动保存。</template>
    <template v-else-if="!snapshot.auto_capture_enabled">本轮自动记录已关闭。</template>
    <template v-else>本轮没有新增或更新记忆。</template>
    <button type="button" @click="openMemoryBoard(scope)">{{ snapshot.project ? '管理项目记忆' : '管理个人记忆' }}</button>
  </p>
  <p v-if="run.stats.memory_error" class="memory-status">
    {{ run.stats.memory_error }} <button type="button" @click="openMemoryBoard(scope)">管理记忆</button>
  </p>
</template>

<style scoped>
.run-context-summary { border: 1px solid var(--border-color); border-radius: 9px; margin-bottom: 12px; }
summary { padding: 13px 15px; cursor: pointer; font-size: var(--font-size-ui); color: var(--text-secondary); overflow-wrap: anywhere; }
summary > span { font-size: var(--font-size-meta); margin-left: 12px; color: var(--text-tertiary); }
.context-body { padding: 0 16px 16px; overflow-wrap: anywhere; }
.context-explainer { color: var(--text-tertiary); font-size: var(--font-size-meta); margin: 0 0 14px; line-height: 1.7; }
dl { display: grid; grid-template-columns: 80px minmax(0,1fr); gap: 12px; font-size: var(--font-size-ui); line-height: 1.7; }
dt { color: var(--text-tertiary); }
dd { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
ul { list-style: none; padding: 0; margin-top: 16px; }
li { padding: 12px 0; border-top: 1px solid var(--border-color-light); }
strong { font-size: var(--font-size-ui); font-weight: 550; }
small { margin-left: 10px; font-size: var(--font-size-caption); color: var(--text-tertiary); }
li p, .context-changes p { font-size: var(--font-size-ui); line-height: 1.8; white-space: pre-wrap; margin-top: 7px; }
.context-changes { border-top: 1px solid var(--border-color); padding-top: 14px; margin-top: 16px; }
.history-sources { margin-top: 12px; }
.history-sources summary { padding-left: 0; }
.history-sources p { font-size: var(--font-size-meta); line-height: 1.8; white-space: pre-wrap; max-height: 200px; overflow: auto; margin: 10px 0 20px; }
.manage-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 14px; margin-top: 10px; }
button { border: 0; background: none; padding: 2px 0; font-size: var(--font-size-meta); color: var(--text-secondary); }
button:hover { text-decoration: underline; }
.memory-status { padding: 8px 0; color: var(--text-tertiary); font-size: var(--font-size-meta); }
.memory-status button { margin-left: 8px; }
</style>
