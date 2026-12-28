-- ============================================================
-- DeepSeek V4 模型配置

-- ============================================================
USE `ai_group`;

-- 1. 确保 DeepSeek 服务商存在（如果未初始化则插入）
INSERT INTO `model_providers` (`id`, `name`, `icon`, `color`, `api_base`, `description`, `sort_order`, `created_at`, `updated_at`)
SELECT 'p-deepseek', 'DeepSeek', 'model', '#8B5CF6', 'https://api.deepseek.com', 'DeepSeek V4 系列模型', 4, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_providers` WHERE `id` = 'p-deepseek');

-- 2. 更新 DeepSeek 服务商 API 地址（已存在时修正）
UPDATE `model_providers`
SET `api_base` = 'https://api.deepseek.com',
    `description` = 'DeepSeek V4 系列模型'
WHERE `id` = 'p-deepseek';

-- 3. 更新旧的 deepseek 模型指向 v4-flash
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-deepseek', 'DeepSeek V4-Flash', 'model', '#8B5CF6', 'DeepSeek V4-Flash，支持非思考与思考模式，上下文1M', 'p-deepseek', 'deepseek-v4-flash', '', '', 0, 1, 4, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-deepseek');

-- 如果已存在则更新
UPDATE `model_configs`
SET `model_name` = 'deepseek-v4-flash',
    `api_key` = '',
    `description` = 'DeepSeek V4-Flash，支持非思考与思考模式，上下文1M',
    `name` = 'DeepSeek V4-Flash'
WHERE `id` = 'm-deepseek';

-- 4. 新增 deepseek-v4-pro 模型
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-deepseek-v4-pro', 'DeepSeek V4-Pro', 'model', '#8B5CF6', 'DeepSeek V4-Pro 高级模型，擅长深度推理与分析', 'p-deepseek', 'deepseek-v4-pro', '', '', 0, 1, 5, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-deepseek-v4-pro');
