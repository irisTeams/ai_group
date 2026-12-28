import { ref } from 'vue'
import type { ChatMode, TaskIntent } from '@/types'

export type { TaskIntent } from '@/types'
export const taskEntries: { value: TaskIntent; label: string; icon: string; description: string; placeholder: string }[] = [
  { value: 'decision', label: '决策建议', icon: 'discussion', description: '多方交叉审阅，给出建议', placeholder: '你在考虑哪些方案？' },
  { value: 'research', label: '资料调研', icon: 'search', description: '查找依据，核对分歧', placeholder: '想查证什么？' },
  { value: 'planning', label: '项目规划', icon: 'branches', description: '延续项目，推进下一步', placeholder: '计划有了哪些新进展？' },
  { value: 'quick', label: '快速回答', icon: 'chat', description: '单个模型直接回答', placeholder: '输入你的问题…' },
]
const taskIntent = ref<TaskIntent | null>('decision')
const taskBusy = ref(false)
export interface ComposerPreferences {
  taskIntent: TaskIntent | null
  webSearch: boolean
  mode: ChatMode
  singleModelId: string | null
  chiefId: string | null
  discussionIds: string[] | null
  knowledge: import('./useKnowledgeScope').KnowledgeSelection
}
const preferences = new Map<string, ComposerPreferences>()
export function useTaskIntent() {
  return { taskIntent, taskBusy,
    remember: (id: string, value: ComposerPreferences) => { preferences.set(id, structuredClone(value)) },
    recall: (id: string) => preferences.get(id),
    forget: (id: string) => preferences.delete(id),
  }
}
