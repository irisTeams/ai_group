-- ============================================================
-- Google Gemini 模型配置（通过 aihubmix 中转接入）
-- AIHubMix 兼容 OpenAI 协议格式

-- API Key: configure in the model settings page
-- ============================================================
USE `ai_group`;

-- 1. 确保 Google AI 服务商存在（通过 aihubmix 中转）
INSERT INTO `model_providers` (`id`, `name`, `icon`, `color`, `api_base`, `description`, `sort_order`, `created_at`, `updated_at`)
SELECT 'p-google', 'Google AI', 'model', '#4285F4', 'https://aihubmix.com/v1', 'Google Gemini 系列模型（通过 AIHubMix 中转）', 3, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_providers` WHERE `id` = 'p-google');

UPDATE `model_providers`
SET `api_base` = 'https://aihubmix.com/v1',
    `description` = 'Google Gemini 系列模型（通过 AIHubMix 中转）'
WHERE `id` = 'p-google';

-- 2. 新增 gemini-3.1-pro-preview 高级预览模型
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-gemini-pro', 'Gemini 3.1 Pro', 'model', '#4285F4', 'Google Gemini 3.1 Pro Preview 高级模型，擅长复杂推理与分析', 'p-google', 'gemini-3.1-pro-preview', '', '', 0, 1, 8, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-gemini-pro');
