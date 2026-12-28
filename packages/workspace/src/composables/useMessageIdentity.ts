import type { Message } from '@/types'
import { useModels } from './useModels'
import { useResearch } from './useResearch'
import { getLogoForModel, getLogoForProvider } from '@/utils/modelIcons'

export function useMessageIdentity() {
  const { models, providers } = useModels()
  const { runById } = useResearch()
  function identity(modelId?: string, runId?: string) {
    const snapshot = runById.value.get(runId || '')?.options.configuration?.models?.find(model => model.id === modelId)
    if (snapshot) return {
      name: snapshot.name, provider: snapshot.provider_name,
      logo: getLogoForProvider(snapshot.model_name) || getLogoForProvider(snapshot.name) || getLogoForProvider(snapshot.provider_name, snapshot.origin),
    }
    const model = models.value.find(item => item.id === modelId)
    const provider = providers.value.find(item => item.id === model?.provider_id)
    return { name: model?.name || '历史模型', provider: provider?.name || '', logo: getLogoForModel(model, provider) }
  }
  function messageIdentity(message?: Message) { return identity(message?.model_id, message?.metadata?.run_id) }
  return { identity, messageIdentity }
}
