import type { AIModel, ModelProvider } from '@/types'
import { getLogoThumbnailForProvider } from './modelIcons'
import { providerPresets } from './providerPresets'

function endpointHost(endpoint?: string): string {
  try {
    const url = new URL(endpoint || '')
    return ['http:', 'https:'].includes(url.protocol) ? url.host : ''
  } catch { return '' }
}

const presetsByHost = new Map(providerPresets.map(preset => [endpointHost(preset.apiBase), preset]))

export function getModelSource(model: AIModel, provider?: ModelProvider) {
  const endpoint = model.api_base || provider?.api_base || ''
  const host = endpointHost(endpoint)
  const preset = presetsByHost.get(host)
  const providerHost = endpointHost(provider?.api_base)
  const overridesProvider = Boolean(host && providerHost && host !== providerHost)
  // Model branding is independent of the service that handles its requests.
  // Exact preset hosts identify known services; custom names remain user-defined.
  const providerName = provider?.name?.trim() || ''
  const name = preset?.name || (overridesProvider ? host : providerName) || host || '未知来源'
  const logo = getLogoThumbnailForProvider(preset?.name || (overridesProvider ? '' : providerName), endpoint)
  const description = `供应商：${name}${host && host !== name ? ` · ${host}` : ''}${providerName && providerName !== name ? `；配置名称：${providerName}` : ''}`
  return { name, host, logo, description }
}
