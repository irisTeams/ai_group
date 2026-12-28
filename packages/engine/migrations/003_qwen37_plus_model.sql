-- ============================================================
-- 通义千问 Qwen3.7-Plus 模型配置


-- 模型: qwen3.7-plus
-- ============================================================
USE `ai_group`;

-- 1. 确保通义千问服务商存在
INSERT INTO `model_providers` (`id`, `name`, `icon`, `color`, `api_base`, `description`, `sort_order`, `created_at`, `updated_at`)
SELECT 'p-qwen', '通义千问', 'model', '#FF6A00', 'https://dashscope.aliyuncs.com/compatible-mode/v1', '阿里云通义千问系列模型', 7, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_providers` WHERE `id` = 'p-qwen');

-- 2. 确保 API 地址正确（已存在时修正）
UPDATE `model_providers`
SET `api_base` = 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    `description` = '阿里云通义千问系列模型'
WHERE `id` = 'p-qwen';

-- 3. 新增 qwen3.7-plus 模型（多模态旗舰，高性价比）
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-qwen37-plus', 'Qwen3.7-Plus', 'model', '#FF6A00', '通义千问 Qwen3.7-Plus 多模态模型，支持图片/视频理解，百万上下文', 'p-qwen', 'qwen3.7-plus', '', '', 0, 1, 10, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-qwen37-plus');
