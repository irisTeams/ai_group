<script setup lang="ts">
import { computed } from 'vue'
import type { AIModel, ModelProvider } from '@/types'
import { getLogoThumbnailForModel } from '@/utils/modelIcons'
import Icon from '@/components/ui/Icon.vue'
import ModelSourceLabel from '@/components/models/ModelSourceLabel.vue'

const props = defineProps<{ model: AIModel; provider?: ModelProvider; busy: boolean }>()
const emit = defineEmits<{
  edit: [id: string]
  chief: [id: string]
  toggle: [id: string]
  delete: [id: string]
}>()
const logo = computed(() => getLogoThumbnailForModel(props.model, props.provider))
</script>

<template>
  <div class="model-row" :class="{ chief: model.is_chief_judge, disabled: !model.enabled }">
    <div class="model-left">
      <div class="model-icon">
        <img v-if="logo" :src="logo" class="model-logo-img" alt="" width="23" height="23" loading="lazy" decoding="async" />
        <Icon v-else name="model" :size="18" />
      </div>
      <div class="model-info" :title="model.context_window ? '上下文长度 ' + model.context_window.toLocaleString() + ' Token' : undefined">
        <div class="model-name" :title="model.name">{{ model.name }}</div>
        <div class="model-meta"><span v-if="model.name !== model.model_name" class="model-id-text" :title="model.model_name">{{ model.model_name }}</span></div>
        <ModelSourceLabel compact class="model-source-detail" :model="model" :provider="provider" />
      </div>
    </div>
    <div class="model-right">
      <div class="model-availability">
        <button class="toggle-switch" role="switch" :aria-checked="model.enabled" :aria-label="`${model.name} 启用状态`" :class="{ on: model.enabled }" :title="model.enabled ? '点击禁用' : '点击启用'" :disabled="busy" @click="emit('toggle', model.id)"><span class="toggle-knob" /></button>
        <span>{{ model.enabled ? '已启用' : '已停用' }}</span>
      </div>
      <div class="model-actions">
        <button class="chief-btn" :class="{ active: model.is_chief_judge }" :title="model.is_chief_judge ? '当前汇总模型' : model.enabled ? '设为汇总模型' : '需先启用模型'" :aria-label="model.is_chief_judge ? `${model.name}，当前汇总模型` : `将 ${model.name} 设为汇总模型`" :aria-pressed="model.is_chief_judge" aria-describedby="chief-model-guide" :disabled="!model.enabled || busy" @click="emit('chief', model.id)"><Icon name="star" :size="15" :weight="model.is_chief_judge ? 'fill' : 'regular'" /></button>
        <button class="edit-icon-btn" aria-haspopup="dialog" title="编辑模型" :aria-label="`编辑 ${model.name}`" :disabled="busy" @click="emit('edit', model.id)"><Icon name="edit" :size="14" /></button>
        <button class="delete-icon-btn" title="删除模型" :aria-label="`删除 ${model.name}`" :disabled="busy" @click="emit('delete', model.id)"><Icon name="trash" :size="14" /></button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.model-list > .model-row.chief { padding: 0; border-color: var(--gray-300); }
.model-row .model-name, .model-row .model-id-text { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.model-row .model-meta:empty { display: none; }
.model-list > .model-row .model-left { margin: 14px 16px 0; }
.model-list > .model-row .model-right { padding: 8px 12px; gap: 6px; }
.model-list > .model-row { gap: 14px; }
@media (max-width: 380px) {
  .model-list > .model-row .model-right { padding: 8px; }
  .model-availability > span { display: none; }
}
</style>
