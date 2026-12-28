<script setup lang="ts">
import { api } from '@/api'
import { useSharedSettings } from '@/composables/useSharedSettings'
import type { BudgetLimits } from '@/types'

const { form, initial, loading, saving, dirty, error, notice, load, save } = useSharedSettings<BudgetLimits>(
  { enforce_limits: false, max_model_calls: 40, max_search_calls: 12, max_total_tokens: 300000, max_output_tokens: 16384, max_response_models: 6 },
  api.getBudgetSettings, api.saveBudgetSettings, '预算已保存，从下一轮开始生效。',
)
const fields: { key: Exclude<keyof BudgetLimits, 'enforce_limits'>; label: string; min: number; max: number; hint: string }[] = [
  { key: 'max_model_calls', label: '每轮模型调用上限', min: 1, max: 256, hint: '包含检索计划、分析、审阅、回应、汇总及自动任务。' },
  { key: 'max_search_calls', label: '每轮搜索调用上限', min: 0, max: 120, hint: '由本轮参与模型共享。' },
  { key: 'max_total_tokens', label: '每轮估算 Token 上限', min: 2000, max: 5000000, hint: '按预计输入和预留输出计算，优先留出汇总额度。' },
  { key: 'max_output_tokens', label: '单次输出 Token 上限', min: 256, max: 131072, hint: '包含模型思考。实际输出还受上下文窗口和服务商限制。' },
  { key: 'max_response_models', label: '最多回应模型', min: 0, max: 6, hint: '每个模型可回应一次质疑，填 0 跳过回应。' },
]
const perAnswer = fields.slice(3)
const perRound = fields.slice(0, 3)
</script>
<template>
  <form class="settings-surface budget-settings" @submit.prevent="save">
    <template v-if="loading || initial">
      <fieldset :disabled="loading || saving" :inert="loading" :aria-busy="loading || saving">
        <label v-for="field in perAnswer" :key="field.key" class="limit-row" :title="field.hint">
          <span>{{ field.label }}</span>
          <input v-model.number="form[field.key]" class="form-input" type="number" :min="field.min"
            :max="field.max" required step="1" :aria-description="field.hint" />
        </label>
        <div class="budget-controls">
          <div class="budget-mode" role="group" aria-label="整轮预算模式">
            <button type="button" :aria-pressed="!form.enforce_limits" @click="form.enforce_limits = false">不限整轮预算</button>
            <button type="button" :aria-pressed="!!form.enforce_limits" @click="form.enforce_limits = true">自定义预算</button>
          </div>
          <button type="submit" class="submit-btn" :disabled="loading || saving || !dirty">{{ saving ? '正在保存…' : '保存预算' }}</button>
        </div>
        <template v-if="form.enforce_limits">
          <label v-for="field in perRound" :key="field.key" class="limit-row" :title="field.hint">
            <span>{{ field.label }}</span>
            <input v-model.number="form[field.key]" class="form-input" type="number" :min="field.min"
              :max="field.max" required step="1" :aria-description="field.hint" />
          </label>
        </template>
      </fieldset>
      <p role="status" class="result">{{ dirty ? '' : notice }}</p>
    </template>
    <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    <button v-if="!loading && !initial" type="button" class="cancel-btn" @click="load">重新加载</button>
  </form>
</template>
<style scoped>
fieldset { min-width: 0; padding: 0; border: 0; }
.limit-row { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding-block: 12px; color: var(--text-secondary); font-size: var(--font-size-body); }
.limit-row:first-child { padding-top: 0; }
.limit-row input { width: min(40%, 155px); padding: 8px 12px; text-align: right; font-variant-numeric: tabular-nums; }
fieldset[inert] :is(input, .budget-mode) { visibility: hidden; }
.budget-controls { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; margin: 14px 0 6px; }
.budget-controls .submit-btn { margin-left: auto; min-width: calc(4em + 36px); }
.budget-mode { flex: 1; max-width: 390px; min-width: min(100%, 14em); display: grid; grid-template-columns: 1fr 1fr; gap: 3px; background: var(--gray-100); border-radius: 10px; padding: 3px; }
.budget-mode button { color: var(--text-tertiary); padding: 9px 4px; background: none; border: 0; border-radius: 7px; }
.budget-mode button:disabled { opacity: 1; }
.budget-mode button[aria-pressed=true] { color: var(--text-primary); background: var(--bg-surface); box-shadow: var(--shadow-sm); font-weight: 550; }
.result { color: var(--text-tertiary); font-size: var(--font-size-meta); line-height: 1.6; min-height: 1.6em; }
@media(max-width: 480px) { .budget-mode { max-width: none; flex-basis: 100%; } }
@media(max-width:480px) { .limit-row { font-size: var(--font-size-ui); gap: 10px; }.limit-row input { padding-inline: 7px; } }
</style>
