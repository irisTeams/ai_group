-- 为 session_messages 表补齐讨论轮次字段
-- 旧库若已存在该字段，可跳过本迁移。

ALTER TABLE `session_messages`
  ADD COLUMN `round` INT NOT NULL DEFAULT 1 COMMENT '讨论轮次编号'
  AFTER `reply_to`;

CREATE INDEX `idx_msg_round`
  ON `session_messages` (`session_id`, `round`);
