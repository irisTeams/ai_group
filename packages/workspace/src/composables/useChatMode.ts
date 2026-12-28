import { ref, watch } from 'vue'
import type { ChatMode } from '@/types'

const chatMode = ref<ChatMode>('discussion')
const selectedSingleModelId = ref<string | null>(null)
const selectedChiefId = ref<string | null>(null)
const selectedDiscussionIds = ref<string[] | null>(null)

watch(chatMode, (newMode) => {
  if (newMode === 'discussion') {
    selectedSingleModelId.value = null
  }
})

function setChatMode(mode: ChatMode) {
  chatMode.value = mode
}

function toggleChatMode() {
  chatMode.value = chatMode.value === 'discussion' ? 'single' : 'discussion'
}

function selectSingleModel(modelId: string | null) {
  selectedSingleModelId.value = modelId
}

export function useChatMode() {
  return {
    chatMode,
    selectedSingleModelId,
    selectedDiscussionIds, selectedChiefId,
    setChatMode,
    toggleChatMode,
    selectSingleModel,
  }
}
