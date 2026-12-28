export class ApiError extends Error {
  readonly status: number
  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

const fields = new Map(Object.entries({
  name: '名称', title: '标题', description: '描述', content: '内容', message: '消息',
  model_id: '模型', model_ids: '参与模型', model_name: '模型名称', provider_name: '服务商名称',
  api_base: '服务地址', api_key: 'API 密钥', context_window: '上下文长度', query: '检索词',
  max_output_tokens: '输出上限', max_calls: '调用次数上限', attachment_ids: '附件',
  knowledge_base_ids: '知识库', project_id: '项目', session_id: '会话', expected_version: '版本',
}))

// Only short, user-facing service messages belong in the UI. Never copy a
// provider response, validation input, stack trace or connection string.
const technical = /[\r\n<>{}\u0000-\u001f]|:\/\/|[a-z]:[\\/]|(?:^|\s)\/(?:home|usr|var|app|tmp)\/|traceback|exception|error\s*[:(]|\[object object\]|\b(?:select|insert|update|delete)\b.*\b(?:from|into|set|where)\b/i
const sensitive = /(?:api[ _-]?key|authorization|bearer|password|token|secret|cookie|密钥|令牌|密码|凭证)\s*["']?\s*(?:[:=：为]|\s+[a-z\d._-]{4,})|\b(?:sk|pk|ghp|xox[bp])[-_][\w.-]{3,}|[a-z\d_+/=-]{32,}/i

export function serviceMessage(value: unknown, fallback: string) {
  if (typeof value !== 'string') return fallback
  const message = value.trim()
  if (!message || message.length > 220 || !/\p{Script=Han}/u.test(message)
    || technical.test(message) || sensitive.test(message)) return fallback
  return message
}

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

function validationMessage(item: Record<string, unknown>) {
  const field = Array.isArray(item.loc)
    ? item.loc.slice().reverse().map(key => typeof key === 'string' && fields.get(key)).find(Boolean)
    : undefined
  const context = record(item.ctx) ? item.ctx : {}
  const name = field || '填写的内容'
  if (item.type === 'missing' && field) return '请填写' + field
  if (item.type === 'string_too_long' && Number.isSafeInteger(context.max_length)) {
    return name + '不能超过 ' + context.max_length + ' 个字符'
  }
  if (item.type === 'string_too_short' && Number.isSafeInteger(context.min_length)) {
    return name + '至少需要 ' + context.min_length + ' 个字符'
  }
  if (item.type === 'greater_than_equal' && Number.isFinite(context.ge)) return name + '不能小于 ' + context.ge
  if (item.type === 'less_than_equal' && Number.isFinite(context.le)) return name + '不能大于 ' + context.le
  if (item.type === 'int_parsing' && field) return field + '需要填写整数'
  if (item.type === 'value_error' && typeof item.msg === 'string') {
    const reason = serviceMessage(item.msg.replace(/^Value error,\s*/i, ''), '')
    if (reason) return reason
  }
  return field ? '请检查' + field + '后重试' : '请检查填写的内容后重试'
}

function statusMessage(status: number) {
  switch (status) {
    case 400: case 422: return '请检查填写的内容后重试'
    case 401: case 403: return '无法访问该服务，请检查权限和密钥设置'
    case 404: return '未找到所需内容，请刷新后重试'
    case 408: case 504: return '请求超时，请稍后重试'
    case 409: return '内容已变化，请刷新后再操作'
    case 413: return '提交的内容过大，请缩小后重试'
    case 429: return '请求过于频繁，请稍后重试'
    case 502: case 503: return '服务暂时不可用，请稍后重试'
    default: return status >= 500 ? '服务处理失败，请稍后重试' : '请求未完成，请稍后重试'
  }
}

export function responseError(status: number, body: unknown) {
  const detail = record(body) ? body.detail ?? body.message : undefined
  if (status === 422 && Array.isArray(detail) && record(detail[0])) return validationMessage(detail[0])
  return serviceMessage(record(detail) ? detail.message : detail, statusMessage(status))
}

export function errorMessage(error: unknown, fallback: string) {
  return error instanceof ApiError ? error.message : fallback
}
