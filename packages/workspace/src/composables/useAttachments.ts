import { computed, ref } from 'vue'
import { apiUrl, request } from '@/api'
import { responseError } from '@/api/errors'
import type { AttachmentDraft, ChatAttachment, AttachmentCapabilities } from '@/types/attachments'
import { useSessions } from './useSessions'
import { useToast } from './useToast'
import { fileExtension } from '@/utils/attachmentFiles'

const drafts = ref<Record<string, AttachmentDraft[]>>({})
const scope = () => useSessions().activeSessionId.value || 'new'
const capabilities = ref<AttachmentCapabilities>()
const capabilityError = ref('')
let capabilityRequest: Promise<void> | undefined
function loadCapabilities() {
  if (capabilities.value) return Promise.resolve()
  return capabilityRequest ||= request<AttachmentCapabilities>('/api/attachments/capabilities')
    .then(value => { capabilities.value = value; capabilityError.value = '' })
    .catch(() => { capabilityError.value = '附件格式读取失败' })
    .finally(() => { capabilityRequest = undefined })
}
const mb = (bytes: number) => bytes / 1024 / 1024
function filesFor(key: string) {
  drafts.value[key] ??= []
  return drafts.value[key]!
}
function dispose(item: AttachmentDraft) { item.controller?.abort(); if (item.preview) URL.revokeObjectURL(item.preview) }
async function upload(item: AttachmentDraft, owner: string) {
  item.status = 'uploading'; item.error = ''; item.progress = 0
  const controller = new AbortController()
  item.controller = controller
  try {
    const value = await new Promise<ChatAttachment>((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open('POST', apiUrl('/api/attachments'))
      xhr.timeout = 180_000
      xhr.upload.onprogress = event => { if (event.lengthComputable) item.progress = Math.round(event.loaded / event.total * 100) }
      xhr.onload = () => {
        try {
          const result = JSON.parse(xhr.responseText)
          if (xhr.status >= 200 && xhr.status < 300) resolve(result)
          else reject(new Error(responseError(xhr.status, result)))
        }
        catch { reject(new Error('上传响应无法读取，请重试')) }
      }
      xhr.onerror = () => reject(new Error('连接中断，请重试'))
      xhr.ontimeout = () => reject(new Error('上传超时，请重试'))
      xhr.onabort = () => reject(new Error('上传已取消'))
      controller.signal.addEventListener('abort', () => xhr.abort(), { once: true })
      const body = new FormData(); body.append('file', item.file); xhr.send(body)
    })
    if (!drafts.value[owner]?.some(file => file.key === item.key)) { await request(`/api/attachments/${value.id}`, { method: 'DELETE' }); return }
    item.attachment = value; item.status = 'ready'; item.progress = 100
  } catch (error) {
    if (!controller.signal.aborted) {
      item.status = 'error'
      item.error = error instanceof Error ? error.message : '上传失败'
    }
  } finally {
    item.controller = undefined
  }
}
export function useAttachments() {
  const items = computed(() => filesFor(scope()))
  async function add(files: File[]) {
    const owner = scope(), list = filesFor(owner)
    if (!capabilities.value) await loadCapabilities()
    const policy = capabilities.value
    if (!policy || drafts.value[owner] !== list) return
    for (const file of files) {
      if (list.some(item => item.file.name === file.name && item.file.size === file.size && item.file.lastModified === file.lastModified)) continue
      const suffix = fileExtension(file.name)
      const group = policy.groups.find(group => group.extensions.includes(suffix))
      if (list.length >= policy.max_files) { useToast().showToast(`每条消息最多添加 ${policy.max_files} 个附件`, 'error'); break }
      if (!group) {
        const conversions: Record<string, string> = { '.doc': '请另存为 DOCX', '.ppt': '请另存为 PPTX 或 PDF', '.zip': '请解压后选择文件' }
        useToast().showToast(`${file.name}：暂不支持此格式，${conversions[suffix] || '请转换为 PDF、Office 文档、文本或图片'}`, 'error'); continue
      }
      if (!file.size || file.size > group.max_bytes) { useToast().showToast(`${file.name}：${!file.size ? '文件为空' : `${group.label}单个不能超过 ${mb(group.max_bytes)} MB`}`, 'error'); continue }
      if (list.reduce((sum, item) => sum + item.file.size, file.size) > policy.max_total_bytes) { useToast().showToast(`附件合计不能超过 ${mb(policy.max_total_bytes)} MB，请分批发送`, 'error'); continue }
      const key = crypto.randomUUID()
      list.push({ key, file, preview: group.id === 'image' ? URL.createObjectURL(file) : undefined, status: 'uploading', progress: 0 })
      void upload(list[list.length - 1]!, owner)
    }
  }
  function remove(key: string) {
    const item = items.value.find(file => file.key === key)
    if (!item) return
    dispose(item)
    drafts.value[scope()] = items.value.filter(file => file.key !== key)
    if (item.attachment) void request(`/api/attachments/${item.attachment.id}`, { method: 'DELETE' }).catch(() => {})
  }
  function discard(owner: string) {
    for (const item of drafts.value[owner] || []) {
      dispose(item)
      if (item.attachment) void request(`/api/attachments/${item.attachment.id}`, { method: 'DELETE' }).catch(() => {})
    }
    delete drafts.value[owner]
  }
  function transfer(from: string, to: string) {
    const list = filesFor(from)
    drafts.value[to] = list; delete drafts.value[from]
  }
  function accepted(owner: string, ids: string[]) {
    const list = filesFor(owner)
    list.filter(item => ids.includes(item.attachment?.id || '')).forEach(dispose)
    drafts.value[owner] = list.filter(item => !ids.includes(item.attachment?.id || ''))
  }
  return { items, add, remove, discard, transfer, accepted, capabilities, capabilityError, loadCapabilities,
    retry: (item: AttachmentDraft) => upload(item, scope()),
    ready: computed(() => items.value.every(item => item.status === 'ready')), ids: computed(() => items.value.flatMap(item => item.attachment ? [item.attachment.id] : [])) }
}
