import { ref } from 'vue'
import type { KnowledgeBase } from '@/types'
import { api } from '@/api'
import { useToast } from './useToast'

const knowledgeItems = ref<KnowledgeBase[]>([])
const knowledgeLoadFailed = ref(false)
const knowledgeLoading = ref(false)
let request = 0
const { showToast } = useToast()

async function refreshKnowledgeBases() {
  const version = ++request
  knowledgeLoading.value = true
  try {
    const items = await api.listKnowledgeBases()
    if (version !== request) return
    knowledgeItems.value = items
    knowledgeLoadFailed.value = false
  } catch {
    if (version === request) knowledgeLoadFailed.value = true
  } finally { if (version === request) knowledgeLoading.value = false }
}

async function toggleKnowledgeItem(id: string) {
  try {
    const result = await api.toggleKnowledgeBase(id)
    const item = knowledgeItems.value.find(k => k.id === id)
    if (item) {
      item.enabled = result.enabled
    }
  } catch (e) {
    console.error('Failed to toggle knowledge base:', e)
    showToast('切换知识库状态失败', 'error')
  }
}

export function useKnowledge() {
  return {
    knowledgeItems,
    knowledgeLoadFailed,
    knowledgeLoading,
    refreshKnowledgeBases,
    toggleKnowledgeItem,
  }
}
