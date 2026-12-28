import type { AIModel, ModelProvider } from '@/types'

const LOGO_MAP: Record<string, string> = {
  openai: 'ChatGPT.svg',
  chatgpt: 'ChatGPT.svg',
  gpt: 'ChatGPT.svg',
  deepseek: 'deepseek.svg',
  claude: 'claude.svg',
  anthropic: 'claude.svg',
  gemini: 'gemini.svg',
  google: 'gemini.svg',
  glm: 'glm.svg',
  zhipu: 'glm.svg',
  qwen: 'qwen.svg',
  tongyi: 'qwen.svg',
  moonshot: 'kimi.svg',
  kimi: 'kimi.svg',
  ollama: 'ollama.svg',
  aihubmix: 'aihubmix.svg',
  minimax: 'minimax.svg',
  doubao: 'doubao.svg',
  volcengine: 'doubao.svg',
  openrouter: 'openrouter.svg',
  siliconflow: 'siliconflow.svg',
  siliconcloud: 'siliconflow.svg',
  stepfun: 'stepfun.svg',
  'step-': 'stepfun.svg',
  xai: 'xai.svg',
  'x.ai': 'xai.svg',
  grok: 'xai.svg',
  mistral: 'mistral.svg',
  mixtral: 'mistral.svg',
  codestral: 'mistral.svg',
  magistral: 'mistral.svg',
  nvidia: 'nvidia.svg',
  nemotron: 'nvidia.svg',
  '硅基': 'siliconflow.svg',
  '阶跃': 'stepfun.svg',
  '英伟达': 'nvidia.svg',
  '月之暗面': 'kimi.svg',
  '火山': 'doubao.svg',
  '字节': 'doubao.svg',
  '豆包': 'doubao.svg',
  '智谱': 'glm.svg',
  '通义': 'qwen.svg',
}

// Match verified hostnames only; arbitrary custom provider labels need not contain a brand.
const HOST_LOGOS: Record<string, string> = {
  'api.openai.com': 'ChatGPT.svg',
  'api.anthropic.com': 'claude.svg',
  'generativelanguage.googleapis.com': 'gemini.svg',
  'api.deepseek.com': 'deepseek.svg',
  'dashscope.aliyuncs.com': 'qwen.svg',
  'api.moonshot.cn': 'kimi.svg',
  'api.moonshot.ai': 'kimi.svg',
  'open.bigmodel.cn': 'glm.svg',
  'api.minimax.cn': 'minimax.svg',
  'api.minimaxi.com': 'minimax.svg',
  'api.minimax.io': 'minimax.svg',
  'ark.cn-beijing.volces.com': 'doubao.svg',
  'api.stepfun.com': 'stepfun.svg',
  'api.stepfun.ai': 'stepfun.svg',
  'api.x.ai': 'xai.svg',
  'api.mistral.ai': 'mistral.svg',
  'integrate.api.nvidia.com': 'nvidia.svg',
  'openrouter.ai': 'openrouter.svg',
  'api.siliconflow.cn': 'siliconflow.svg',
  'api.siliconflow.com': 'siliconflow.svg',
  'aihubmix.com': 'aihubmix.svg',
}

export function getLogoForProvider(name: string, apiBase?: string): string | null {
  const key = name.toLowerCase().trim()
  for (const [match, logo] of Object.entries(LOGO_MAP)) {
    if (key.includes(match)) {
      return `/logos/${logo}`
    }
  }
  if (apiBase) {
    try {
      const logo = HOST_LOGOS[new URL(apiBase).hostname.toLowerCase()]
      if (logo) return `/logos/${logo}`
    } catch { /* An incomplete custom endpoint has no known brand yet. */ }
  }
  return null
}

export function getLogoPath(name: string): string {
  return getLogoForProvider(name) || ''
}

// 72px transparent raster copies keep dense settings lists from repeatedly
// parsing/rasterizing the original traced SVGs (some contain 1,000+ paths).
export function getLogoThumbnailForProvider(name: string, apiBase?: string): string | null {
  return getLogoForProvider(name, apiBase)?.replace(/\.svg$/, '.png') || null
}

export function getLogoForModel(model?: AIModel, provider?: ModelProvider): string | null {
  if (!model) return null
  return getLogoForProvider(model.model_name) || getLogoForProvider(model.name) ||
    getLogoForProvider(provider?.name || '', model.api_base || provider?.api_base)
}

export function getLogoThumbnailForModel(model?: AIModel, provider?: ModelProvider): string | null {
  return getLogoForModel(model, provider)?.replace(/\.svg$/, '.png') || null
}
