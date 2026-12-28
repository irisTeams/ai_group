// Keep original source attributions readable when reopening historical runs.
const names = new Map<string, string>([
  ['exa', 'Exa'], ['parallel', 'Parallel'], ['firecrawl', 'Firecrawl'], ['keenable', 'Keenable'],
  ['deepseek', 'DeepSeek'], ['none', '未发出请求'],
  ['zhipu', '智谱'], ['kimi', 'Kimi'], ['custom', '自定义'],
])

export function searchChannelName(provider: string) {
  const [name = '', channel] = provider.split('#')
  return (names.get(name) ?? name) + (channel ? ' · 渠道 ' + channel : '')
}
