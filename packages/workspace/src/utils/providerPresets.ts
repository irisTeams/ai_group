export interface ProviderPreset {
  id: string
  name: string
  group: '官方接口' | '聚合服务' | '本地服务' | '自定义'
  apiBase: string
}

export const providerPresets: ProviderPreset[] = [
  { id: 'openai', name: 'OpenAI', group: '官方接口', apiBase: 'https://api.openai.com/v1' },
  { id: 'deepseek', name: 'DeepSeek', group: '官方接口', apiBase: 'https://api.deepseek.com' },
  { id: 'gemini', name: 'Google Gemini', group: '官方接口', apiBase: 'https://generativelanguage.googleapis.com/v1beta/openai' },
  { id: 'qwen', name: '通义千问', group: '官方接口', apiBase: 'https://dashscope.aliyuncs.com/compatible-mode/v1' },
  { id: 'anthropic', name: 'Anthropic / Claude', group: '官方接口', apiBase: 'https://api.anthropic.com/v1' },
  { id: 'moonshot', name: 'Kimi / Moonshot', group: '官方接口', apiBase: 'https://api.moonshot.cn/v1' },
  { id: 'zhipu', name: '智谱 AI', group: '官方接口', apiBase: 'https://open.bigmodel.cn/api/paas/v4' },
  { id: 'minimax', name: 'MiniMax', group: '官方接口', apiBase: 'https://api.minimax.cn/v1' },
  { id: 'doubao', name: '字节豆包', group: '官方接口', apiBase: 'https://ark.cn-beijing.volces.com/api/v3' },
  { id: 'stepfun', name: '阶跃星辰', group: '官方接口', apiBase: 'https://api.stepfun.com/v1' },
  { id: 'xai', name: 'xAI / Grok', group: '官方接口', apiBase: 'https://api.x.ai/v1' },
  { id: 'mistral', name: 'Mistral AI', group: '官方接口', apiBase: 'https://api.mistral.ai/v1' },
  { id: 'nvidia', name: 'NVIDIA NIM', group: '官方接口', apiBase: 'https://integrate.api.nvidia.com/v1' },
  { id: 'openrouter', name: 'OpenRouter', group: '聚合服务', apiBase: 'https://openrouter.ai/api/v1' },
  { id: 'siliconflow', name: '硅基流动', group: '聚合服务', apiBase: 'https://api.siliconflow.cn/v1' },
  { id: 'aihubmix', name: 'AIhubmix', group: '聚合服务', apiBase: 'https://aihubmix.com/v1' },
  { id: 'ollama', name: 'Ollama', group: '本地服务', apiBase: 'http://localhost:11434/v1' },
]
