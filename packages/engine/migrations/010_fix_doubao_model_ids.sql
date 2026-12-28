-- ============================================================
-- 修正豆包 Doubao 模型 ID：添加火山引擎要求的日期后缀
-- 火山引擎 Ark API 的 model ID 格式: doubao-seed-X-Y-Z-YYMMDD
-- ============================================================
USE `ai_group`;

UPDATE `model_configs`
SET `model_name` = 'doubao-seed-2-1-pro-260628',
    `description` = '豆包 Seed 2.1 Pro，旗舰 Agent 通用模型，全面升级编程与智能体能力',
    `updated_at` = NOW()
WHERE `id` = 'm-doubao-seed-2-1-pro';

UPDATE `model_configs`
SET `model_name` = 'doubao-seed-2-1-turbo-260628',
    `description` = '豆包 Seed 2.1 Turbo，高性能推理，极速响应，适合规模化落地',
    `updated_at` = NOW()
WHERE `id` = 'm-doubao-seed-2-1-turbo';

UPDATE `model_configs`
SET `model_name` = 'doubao-seed-2-0-lite-260215',
    `description` = '豆包 Seed 2.0 Lite，全模态理解模型，支持视频/图像/音频/文本',
    `updated_at` = NOW()
WHERE `id` = 'm-doubao-seed-2-0-lite';
