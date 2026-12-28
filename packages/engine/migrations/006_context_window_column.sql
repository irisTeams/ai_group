-- ============================================================
-- 为 model_configs 表添加 context_window 字段
-- 用于 L2 跨轮会话记忆：每个模型根据窗口大小自适应历史上下文
-- ============================================================
USE `ai_group`;

-- 1. 添加 context_window 列（默认 128K，大多数 API 兼容）
ALTER TABLE `model_configs`
  ADD COLUMN `context_window` INT NOT NULL DEFAULT 131072
  COMMENT '模型上下文窗口大小（tokens），用于自适应历史记忆裁剪'
  AFTER `enabled`;

-- 2. 更新已存在模型的 context_window 为实际值
UPDATE `model_configs` SET `context_window` = 1048576 WHERE `model_name` = 'deepseek-v4-flash';
UPDATE `model_configs` SET `context_window` = 1048576 WHERE `model_name` = 'deepseek-v4-pro';
UPDATE `model_configs` SET `context_window` = 1000000 WHERE `model_name` = 'qwen3.7-plus';
UPDATE `model_configs` SET `context_window` = 1048576 WHERE `model_name` = 'gpt-5.5';
UPDATE `model_configs` SET `context_window` = 1048576 WHERE `model_name` = 'gpt-5.5-free';
UPDATE `model_configs` SET `context_window` = 1048576 WHERE `model_name` = 'gpt-5.4';
UPDATE `model_configs` SET `context_window` = 131072  WHERE `model_name` = 'gpt-5.4-mini';
UPDATE `model_configs` SET `context_window` = 32768   WHERE `model_name` = 'gpt-5.4-nano';
UPDATE `model_configs` SET `context_window` = 200000  WHERE `model_name` = 'claude-opus-4-8';
UPDATE `model_configs` SET `context_window` = 200000  WHERE `model_name` = 'claude-opus-4-8-think';
UPDATE `model_configs` SET `context_window` = 200000  WHERE `model_name` = 'claude-opus-4-7';
UPDATE `model_configs` SET `context_window` = 200000  WHERE `model_name` = 'claude-opus-4-7-think';
UPDATE `model_configs` SET `context_window` = 200000  WHERE `model_name` = 'claude-haiku-4-5';
UPDATE `model_configs` SET `context_window` = 1048576 WHERE `model_name` = 'gemini-3.1-pro-preview';
