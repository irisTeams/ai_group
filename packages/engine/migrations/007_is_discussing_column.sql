-- ============================================================
-- 为 sessions 表添加 is_discussing 字段
-- 用于并发讨论防护和取消逻辑
-- ============================================================
USE `ai_group`;

ALTER TABLE `sessions`
  ADD COLUMN `is_discussing` TINYINT(1) NOT NULL DEFAULT 0
  COMMENT '是否有讨论正在运行'
  AFTER `message_count`;
