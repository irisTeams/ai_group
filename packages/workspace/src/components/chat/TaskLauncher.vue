<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { projectApi } from '@/api/projects'
import { useDiscussion } from '@/composables/useDiscussion'
import { useDiscussionStream } from '@/composables/useDiscussionStream'
import { useProjects } from '@/composables/useProjects'
import { useResearch } from '@/composables/useResearch'
import { taskEntries, useTaskIntent, type TaskIntent } from '@/composables/useTaskIntent'
import ProjectContextBar from '@/components/projects/ProjectContextBar.vue'
import Icon from '@/components/ui/Icon.vue'

const { taskIntent, taskBusy } = useTaskIntent()
const { webSearch } = useResearch()
const { activeSessionId, isPreparingMessage, isSwitchingSession, isCreatingSession,
  chatModels, preferredSingleModel, chatMode, selectedSingleModelId, chooseTask, selectSingleModel, setSidebarTab } = useDiscussion()
const { selectionVersion } = useDiscussionStream()
const { context, contextBusy, contextError, selectedProject, refreshProjects, updateContext, openProject } = useProjects()
const blocked = computed(() => taskBusy.value || contextBusy.value || isPreparingMessage.value || isSwitchingSession.value || isCreatingSession.value)
const error = ref('')
const dialog = ref<HTMLDialogElement>()
const contextReset = ref(0)
const createdProject = ref<string>()
const form = reactive({ name: '', goal: '', constraints: '', deadline: '' })
function resetProject() {
  dialog.value?.close()
  createdProject.value = undefined
  error.value = ''
  Object.assign(form, { name: '', goal: '', constraints: '', deadline: '' })
}
watch(activeSessionId, resetProject)
function openNewProject() {
  if (blocked.value) return
  dialog.value?.showModal()
}
function focusContext() {
  document.querySelector<HTMLElement>('.task-launcher .project-context-bar summary')?.focus({ preventScroll: true })
}
function choose(intent: TaskIntent) {
  if (blocked.value) return
  contextReset.value++
  chooseTask(intent)
}
function projectChanged() {
  if (chatMode.value === 'single' && !chatModels.value.some(model => model.id === selectedSingleModelId.value)) {
    selectSingleModel(preferredSingleModel.value?.id ?? null)
  }
  if (selectedProject.value?.allow_web_search === false) webSearch.value = false
}
async function createProject() {
  if (blocked.value) return
  const id = activeSessionId.value
  const version = selectionVersion()
  const isCurrent = () => activeSessionId.value === id && selectionVersion() === version
  taskBusy.value = true
  error.value = ''
  try {
    if (!createdProject.value) {
      const result = await projectApi.save({ name: form.name.trim(),
        profile: { goal: form.goal.trim(), constraints: form.constraints.trim(), deadline: form.deadline.trim(), background: '', options: '', unknowns: '' },
        include_personal: true, allow_web_search: true, allowed_model_ids: [], knowledge_base_ids: [], archived: false })
      if (isCurrent()) createdProject.value = result.id
    }
    await refreshProjects()
    if (!isCurrent()) return
    if (await updateContext(id, { project_id: createdProject.value }, isCurrent)) {
      resetProject()
      await nextTick()
      document.querySelector<HTMLTextAreaElement>('#message-input')?.focus({ preventScroll: true })
    } else if (isCurrent()) error.value = contextError.value || '项目关联失败，请重试'
  } catch (e) { if (isCurrent()) error.value = e instanceof Error ? e.message : '项目未保存，请重试' }
  finally { taskBusy.value = false }
}
</script>

<template>
  <section class="task-launcher" aria-label="开始一项任务">
    <div class="task-choices">
      <button v-for="entry in taskEntries" :key="entry.value" type="button" :aria-pressed="taskIntent === entry.value"
        :title="entry.description" :disabled="blocked" @click="choose(entry.value)">
        <Icon :name="entry.icon" :size="17" />{{ entry.label }}
        <Icon class="task-check" name="check" :size="14" />
      </button>
    </div>
    <ProjectContextBar empty :busy="blocked" :reset-key="contextReset" @project-change="projectChanged">
      <template #project-actions>
        <button v-if="selectedProject" type="button" class="context-action" :disabled="blocked" @click="openProject(selectedProject.id)">项目资料<Icon name="arrow-up-right" :size="13" /></button>
        <button v-if="taskIntent === 'planning'" type="button" class="context-action" :disabled="blocked" aria-haspopup="dialog" @click="openNewProject">新建项目<Icon name="plus" :size="13" /></button>
      </template>
      <template #project-details>
        <div v-if="taskIntent === 'research'" class="research-readiness">
          <span v-if="selectedProject?.allow_web_search === false">项目禁止联网</span>
          <button class="context-action" @click="setSidebarTab('knowledge')">管理资料<Icon name="arrow-up-right" :size="12" /></button>
        </div>
      </template>
    </ProjectContextBar>
    <dialog ref="dialog" aria-label="新建项目" class="task-dialog" @keydown.stop
      @cancel="blocked && $event.preventDefault()" @click.self="!blocked && dialog?.close()" @close="!context.project_id && focusContext()">
      <form class="task-project-form" @submit.prevent="createProject">
        <header><h2>新建项目</h2><button type="button" aria-label="关闭新建项目" class="icon-button" :disabled="blocked" @click="dialog?.close()"><Icon name="x" /></button></header>
        <fieldset :disabled="blocked || !!createdProject">
          <label>项目名称<input v-model="form.name" autofocus required maxlength="100" /></label>
          <label>项目目标<input v-model="form.goal" required maxlength="1800" /></label>
          <label>限制条件<textarea v-model="form.constraints" maxlength="2500" rows="2" /></label>
          <label>期限（可选）<input v-model="form.deadline" maxlength="100" /></label>
        </fieldset>
        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        <footer>
          <button type="button" class="cancel-btn" :disabled="blocked" @click="dialog?.close()">取消</button>
          <button type="submit" class="submit-btn" :disabled="blocked">{{ createdProject ? '关联已创建的项目' : '创建并关联' }}</button>
        </footer>
      </form>
    </dialog>
  </section>
</template>

<style scoped>
.task-launcher { container: tasks / inline-size; }
.task-choices { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-bottom: 12px; }
.task-choices > button { display: flex; align-items: center; gap: 8px; font-size: var(--font-size-ui); font-weight: 500; white-space: nowrap; border: 1px solid var(--border-color); border-radius: 10px; background: var(--bg-surface); padding: 0 14px; min-height: 48px; color: var(--text-secondary); transition: border-color 120ms, background-color 120ms; }
.task-choices > button:hover:not(:disabled) { border-color: var(--gray-400); }
.task-choices > button:disabled { opacity: 1; }
.task-choices > button[aria-pressed="true"] { background: var(--gray-100); border-color: var(--gray-300); color: var(--text-primary); }
.task-check { margin-left: auto; visibility: hidden; }
[aria-pressed="true"] .task-check { visibility: visible; }
.context-action { display: inline-flex; align-items: center; gap: 5px; padding: 3px 0; min-height: 34px; border: 0; background: none; color: var(--text-secondary); font-size: var(--font-size-ui); white-space: nowrap; }
.context-action:hover:not(:disabled) { color: var(--text-primary); text-decoration: underline; }
.research-readiness { display: flex; align-items: center; justify-content: space-between; font-size: var(--font-size-ui); color: var(--text-secondary); }
.task-dialog { width: min(490px, 100vw - 28px); max-height: calc(100dvh - 28px); margin: auto; color: var(--text-primary); background: var(--bg-surface); border: 1px solid var(--border-color); border-radius: 16px; box-shadow: var(--shadow-xl); }
.task-dialog::backdrop { background: var(--alpha-18181845); }
.task-project-form { padding: 22px; }
.task-project-form header, .task-project-form footer { display: flex; align-items: center; gap: 12px; }
.task-project-form header { justify-content: space-between; margin-bottom: 18px; }
.task-project-form footer { margin-top: 22px; justify-content: flex-end; }
.task-project-form h2 { font-size: var(--font-size-section); font-weight: 550; }
.task-project-form fieldset { display: grid; gap: 14px; border: 0; min-width: 0; }
.task-project-form label { display: grid; gap: 7px; color: var(--text-secondary); font-size: var(--font-size-ui); min-width: 0; }
.task-project-form input, .task-project-form textarea { border: 1px solid var(--border-color-input); border-radius: 7px; padding: 9px 10px; width: 100%; min-width: 0; font-size: var(--font-size-body); background: var(--bg-surface); color: var(--text-primary); resize: vertical; }
@container tasks (max-width: 600px) {
  .task-choices { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; }
  .task-choices > button { padding-inline: 10px; min-height: 44px; gap: 6px; }
}
@container tasks (max-width: 310px) {
  .task-choices > button { padding-inline: 8px; gap: 4px; }
}
@media(prefers-reduced-motion: reduce) { .task-choices > button { transition: none; } }
</style>
