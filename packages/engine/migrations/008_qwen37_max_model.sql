-- ============================================================
-- 通义千问 Qwen3.7-Max 模型上下文窗口设置

-- 模型: qwen3.7-max / qwen3.7-max-2026-05-17
-- 上下文窗口: 1,000,000 tokens（百万级，与 Plus 一致）
-- ============================================================
USE `ai_group`;

-- 1. 确保已存在 qwen3.7-max-2026-05-17 或 qwen3.7-max 模型记录时，更新上下文窗口
UPDATE `model_configs` SET `context_window` = 1000000
WHERE `model_name` IN ('qwen3.7-max', 'qwen3.7-max-2026-05-17');

-- 2. 若 qwen3.7-max-2026-05-17 模型记录不存在，插入一条
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `context_window`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-qwen37-max', 'Qwen3.7-Max', 'model', '#FF6A00', '通义千问 Qwen3.7-Max 旗舰模型，百万上下文，Agent 原生设计', 'p-qwen', 'qwen3.7-max-2026-05-17', '', '', 0, 1, 1000000, 11, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `model_name` IN ('qwen3.7-max', 'qwen3.7-max-2026-05-17'));
