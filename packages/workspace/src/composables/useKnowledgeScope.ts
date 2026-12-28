import { computed, ref, watch } from 'vue'
import { useKnowledge } from './useKnowledge'
import { useProjects } from './useProjects'

const { knowledgeItems } = useKnowledge()
const { context, selectedProject } = useProjects()
const projectId = computed(() => context.value.project_id)
const available = computed(() => knowledgeItems.value.filter(item => item.enabled &&
  (!projectId.value || selectedProject.value?.knowledge_base_ids.includes(item.id))))
// undefined inherits the project's allowed collections. [] explicitly disables them.
const override = ref<string[]>()
const selected = computed(() => available.value.filter(item =>
  override.value ? override.value.includes(item.id) : !!projectId.value))

watch(projectId, () => { override.value = undefined }, { flush: 'sync' })

export interface KnowledgeSelection {
  projectId: string | null
  ids?: string[]
}

function selection(): KnowledgeSelection {
  return { projectId: projectId.value, ids: override.value && selected.value.map(item => item.id) }
}

function restore(value?: KnowledgeSelection) {
  override.value = value?.projectId === projectId.value && value.ids ? [...value.ids] : undefined
}

export function useKnowledgeScope() {
  return { available, selected, override, selection, restore, projectId }
}
