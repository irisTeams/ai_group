-- ============================================================
-- 智谱 AI GLM 4.7 / 5.2 模型 + 字节豆包 Doubao Seed 系列模型


-- ============================================================
USE `ai_group`;

-- ============================================================
-- 1. 智谱 AI - 更新提供商并添加 GLM 4.7 / 5.2 模型
-- ============================================================

-- 确保智谱 AI 提供商存在
INSERT INTO `model_providers` (`id`, `name`, `icon`, `color`, `api_base`, `description`, `sort_order`, `created_at`, `updated_at`)
SELECT 'p-zhipu', '智谱 AI', 'model', '#1E90FF', 'https://open.bigmodel.cn/api/paas/v4', '智谱 AI GLM 系列大模型（兼容 OpenAI 协议）', 6, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_providers` WHERE `id` = 'p-zhipu');

-- 更新智谱 AI 提供商信息
UPDATE `model_providers`
SET `api_base` = 'https://open.bigmodel.cn/api/paas/v4',
    `description` = '智谱 AI GLM 系列大模型（兼容 OpenAI 协议）',
    `name` = '智谱 AI',
    `icon` = 'model',
    `color` = '#1E90FF'
WHERE `id` = 'p-zhipu';

-- GLM-4.7 模型
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `context_window`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-glm-4-7', 'GLM-4.7', 'model', '#1E90FF', '智谱 GLM-4.7 大模型，高效推理，通用场景首选', 'p-zhipu', 'glm-4.7', '', '', 0, 1, 128000, 12, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-glm-4-7');

-- GLM-5.2 模型
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `context_window`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-glm-5-2', 'GLM-5.2', 'model', '#1E90FF', '智谱 GLM-5.2 旗舰大模型，最强推理能力，支持深度思考', 'p-zhipu', 'glm-5.2', '', '', 0, 1, 200000, 13, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-glm-5-2');

-- ============================================================
-- 2. 字节跳动 - 豆包 Doubao Seed 系列模型（火山引擎 Ark）
-- ============================================================

-- 确保字节豆包提供商存在
INSERT INTO `model_providers` (`id`, `name`, `icon`, `color`, `api_base`, `description`, `sort_order`, `created_at`, `updated_at`)
SELECT 'p-doubao', '字节豆包', 'model', '#3370FF', 'https://ark.cn-beijing.volces.com/api/v3', '字节跳动豆包大模型（火山引擎 Ark，兼容 OpenAI 协议）', 10, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_providers` WHERE `id` = 'p-doubao');

-- 更新字节豆包提供商信息
UPDATE `model_providers`
SET `api_base` = 'https://ark.cn-beijing.volces.com/api/v3',
    `description` = '字节跳动豆包大模型（火山引擎 Ark，兼容 OpenAI 协议）',
    `name` = '字节豆包',
    `icon` = 'model',
    `color` = '#3370FF'
WHERE `id` = 'p-doubao';

-- Doubao-Seed-2.0-lite 模型 (model ID 需带日期后缀 -260215)
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `context_window`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-doubao-seed-2-0-lite', 'Doubao Seed 2.0 Lite', 'model', '#3370FF', '豆包 Seed 2.0 Lite，全模态理解，支持视频/图像/音频/文本', 'p-doubao', 'doubao-seed-2-0-lite-260215', '', '', 0, 1, 128000, 14, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-doubao-seed-2-0-lite');

-- Doubao-Seed-2.1-turbo 模型 (model ID 需带日期后缀 -260628)
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `context_window`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-doubao-seed-2-1-turbo', 'Doubao Seed 2.1 Turbo', 'model', '#3370FF', '豆包 Seed 2.1 Turbo，高性能推理，极速响应，适合规模化落地', 'p-doubao', 'doubao-seed-2-1-turbo-260628', '', '', 0, 1, 256000, 15, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-doubao-seed-2-1-turbo');

-- Doubao-Seed-2.1-pro 模型 (model ID 需带日期后缀 -260628)
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `context_window`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-doubao-seed-2-1-pro', 'Doubao Seed 2.1 Pro', 'model', '#3370FF', '豆包 Seed 2.1 Pro，旗舰 Agent 通用模型，全面升级编程与智能体能力', 'p-doubao', 'doubao-seed-2-1-pro-260628', '', '', 0, 1, 256000, 16, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-doubao-seed-2-1-pro');
