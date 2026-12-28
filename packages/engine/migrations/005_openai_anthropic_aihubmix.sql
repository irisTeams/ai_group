-- ============================================================
-- OpenAI GPT 和 Anthropic Claude 模型配置（通过 aihubmix 中转接入）

-- API Key: configure in the model settings page
-- ============================================================
USE `ai_group`;

-- ============================================================
-- 1. OpenAI 服务商 + GPT 模型
-- ============================================================
INSERT INTO `model_providers` (`id`, `name`, `icon`, `color`, `api_base`, `description`, `sort_order`, `created_at`, `updated_at`)
SELECT 'p-openai', 'OpenAI', 'model', '#10A37F', 'https://aihubmix.com/v1', 'OpenAI GPT 系列模型（通过 AIHubMix 中转）', 1, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_providers` WHERE `id` = 'p-openai');

UPDATE `model_providers`
SET `api_base` = 'https://aihubmix.com/v1',
    `description` = 'OpenAI GPT 系列模型（通过 AIHubMix 中转）'
WHERE `id` = 'p-openai';

-- GPT-5.5
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-gpt55', 'GPT-5.5', 'model', '#10A37F', 'OpenAI GPT-5.5，旗舰编码与智能体模型，上下文1M', 'p-openai', 'gpt-5.5', '', '', 0, 1, 11, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-gpt55');

-- GPT-5.5-free
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-gpt55-free', 'GPT-5.5 Free', 'model', '#10A37F', 'OpenAI GPT-5.5 免费版本', 'p-openai', 'gpt-5.5-free', '', '', 0, 1, 12, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-gpt55-free');

-- GPT-5.4
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-gpt54', 'GPT-5.4', 'model', '#10A37F', 'OpenAI GPT-5.4，上一代旗舰模型', 'p-openai', 'gpt-5.4', '', '', 0, 1, 13, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-gpt54');

-- GPT-5.4-mini
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-gpt54-mini', 'GPT-5.4 Mini', 'model', '#10A37F', 'OpenAI GPT-5.4 Mini 轻量高效模型', 'p-openai', 'gpt-5.4-mini', '', '', 0, 1, 14, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-gpt54-mini');

-- GPT-5.4-nano
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-gpt54-nano', 'GPT-5.4 Nano', 'model', '#10A37F', 'OpenAI GPT-5.4 Nano 超轻量快速模型', 'p-openai', 'gpt-5.4-nano', '', '', 0, 1, 15, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-gpt54-nano');

-- ============================================================
-- 2. Anthropic 服务商 + Claude 模型
-- ============================================================
INSERT INTO `model_providers` (`id`, `name`, `icon`, `color`, `api_base`, `description`, `sort_order`, `created_at`, `updated_at`)
SELECT 'p-anthropic', 'Anthropic', 'model', '#D97706', 'https://aihubmix.com/v1', 'Anthropic Claude 系列模型（通过 AIHubMix 中转）', 2, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_providers` WHERE `id` = 'p-anthropic');

UPDATE `model_providers`
SET `api_base` = 'https://aihubmix.com/v1',
    `description` = 'Anthropic Claude 系列模型（通过 AIHubMix 中转）'
WHERE `id` = 'p-anthropic';

-- Claude Opus 4-8
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-claude-opus48', 'Claude Opus 4.8', 'model', '#D97706', 'Anthropic Claude Opus 4.8，最强复杂推理与智能体编程模型', 'p-anthropic', 'claude-opus-4-8', '', '', 0, 1, 16, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-claude-opus48');

-- Claude Opus 4-8 Think
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-claude-opus48-think', 'Claude Opus 4.8 Think', 'model', '#D97706', 'Anthropic Claude Opus 4.8 思考模式，深度推理', 'p-anthropic', 'claude-opus-4-8-think', '', '', 0, 1, 17, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-claude-opus48-think');

-- Claude Opus 4-7
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-claude-opus47', 'Claude Opus 4.7', 'model', '#D97706', 'Anthropic Claude Opus 4.7，上一代旗舰模型', 'p-anthropic', 'claude-opus-4-7', '', '', 0, 1, 18, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-claude-opus47');

-- Claude Opus 4-7 Think
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-claude-opus47-think', 'Claude Opus 4.7 Think', 'model', '#D97706', 'Anthropic Claude Opus 4.7 思考模式，深度推理', 'p-anthropic', 'claude-opus-4-7-think', '', '', 0, 1, 19, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-claude-opus47-think');

-- Claude Haiku 4-5
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `api_key`, `is_chief_judge`, `enabled`, `sort_order`, `created_at`, `updated_at`)
SELECT 'm-claude-haiku45', 'Claude Haiku 4.5', 'model', '#D97706', 'Anthropic Claude Haiku 4.5 轻量快速模型', 'p-anthropic', 'claude-haiku-4-5', '', '', 0, 1, 20, NOW(), NOW()
WHERE NOT EXISTS (SELECT 1 FROM `model_configs` WHERE `id` = 'm-claude-haiku45');
