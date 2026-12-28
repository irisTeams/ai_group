-- ============================================================
-- AI 辩论工坊 - 数据库建表脚本
-- 数据库: ai_group
-- ============================================================

CREATE DATABASE IF NOT EXISTS `ai_group` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE `ai_group`;

-- -----------------------------------------------------------
-- 1. 模型服务商表
-- -----------------------------------------------------------
DROP TABLE IF EXISTS `model_providers`;
CREATE TABLE `model_providers` (
  `id`          VARCHAR(36)  NOT NULL PRIMARY KEY,
  `name`        VARCHAR(100) NOT NULL COMMENT '服务商名称，如 OpenAI、DeepSeek',
  `icon`        VARCHAR(10)  NOT NULL DEFAULT 'model' COMMENT '图标标识',
  `color`       VARCHAR(7)   NOT NULL DEFAULT '#10A37F' COMMENT '主题色',
  `api_base`    VARCHAR(512) NOT NULL DEFAULT '' COMMENT '默认 API 地址',
  `description` VARCHAR(500) NOT NULL DEFAULT '' COMMENT '描述',
  `sort_order`  INT          NOT NULL DEFAULT 0 COMMENT '排序',
  `created_at`  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模型服务商';

-- -----------------------------------------------------------
-- 2. 模型配置表
-- -----------------------------------------------------------
DROP TABLE IF EXISTS `model_configs`;
CREATE TABLE `model_configs` (
  `id`              VARCHAR(36)  NOT NULL PRIMARY KEY,
  `name`            VARCHAR(100) NOT NULL COMMENT '模型显示名称，如 GPT-4o',
  `icon`            VARCHAR(10)  NOT NULL DEFAULT 'model' COMMENT '图标标识',
  `color`           VARCHAR(7)   NOT NULL DEFAULT '#10A37F' COMMENT '主题色',
  `description`     VARCHAR(500) NOT NULL DEFAULT '' COMMENT '描述',
  `provider_id`     VARCHAR(36)  NOT NULL COMMENT '关联服务商 ID',
  `model_name`      VARCHAR(200) NOT NULL DEFAULT '' COMMENT '实际模型标识，如 gpt-4o',
  `api_base`        VARCHAR(512) NOT NULL DEFAULT '' COMMENT 'API 地址（覆盖服务商默认）',
  `api_key`         VARCHAR(512) NOT NULL DEFAULT '' COMMENT 'API 密钥（加密存储）',
  `is_chief_judge`  TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '是否为主审官',
  `enabled`         TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否启用',
  `sort_order`      INT          NOT NULL DEFAULT 0 COMMENT '排序',
  `created_at`      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  INDEX `idx_provider` (`provider_id`),
  CONSTRAINT `fk_model_provider` FOREIGN KEY (`provider_id`) REFERENCES `model_providers`(`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI 模型配置';

-- -----------------------------------------------------------
-- 3. 知识库表
-- -----------------------------------------------------------
DROP TABLE IF EXISTS `knowledge_bases`;
CREATE TABLE `knowledge_bases` (
  `id`            VARCHAR(36)  NOT NULL PRIMARY KEY,
  `name`          VARCHAR(200) NOT NULL COMMENT '知识库名称',
  `description`   TEXT         COMMENT '描述',
  `file_type`     VARCHAR(20)  NOT NULL DEFAULT 'pdf' COMMENT '默认文件类型',
  `file_size`     VARCHAR(50)  NOT NULL DEFAULT '0 KB' COMMENT '总大小',
  `status`        VARCHAR(20)  NOT NULL DEFAULT '已创建' COMMENT '已创建/处理中/已索引/失败',
  `enabled`       TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否启用',
  `doc_count`     INT          NOT NULL DEFAULT 0 COMMENT '文档数量',
  `chunk_count`   INT          NOT NULL DEFAULT 0 COMMENT 'chunk 数量',
  `created_at`    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  INDEX `idx_kb_status` (`status`),
  INDEX `idx_kb_enabled` (`enabled`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识库';

-- -----------------------------------------------------------
-- 4. 文档表
-- -----------------------------------------------------------
DROP TABLE IF EXISTS `documents`;
CREATE TABLE `documents` (
  `id`            VARCHAR(36)  NOT NULL PRIMARY KEY,
  `kb_id`         VARCHAR(36)  NOT NULL COMMENT '所属知识库 ID',
  `filename`      VARCHAR(500) NOT NULL COMMENT '文件名',
  `file_type`     VARCHAR(20)  NOT NULL DEFAULT '' COMMENT '文件类型扩展名',
  `file_size`     INT          NOT NULL DEFAULT 0 COMMENT '文件大小（字节）',
  `status`        VARCHAR(20)  NOT NULL DEFAULT '待处理' COMMENT '待处理/处理中/已索引/失败',
  `chunk_count`   INT          NOT NULL DEFAULT 0 COMMENT 'chunk 数量',
  `error_msg`     TEXT         COMMENT '处理失败时的错误信息',
  `created_at`    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  INDEX `idx_doc_kb` (`kb_id`),
  INDEX `idx_doc_status` (`status`),
  CONSTRAINT `fk_doc_kb` FOREIGN KEY (`kb_id`) REFERENCES `knowledge_bases`(`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='文档';

-- -----------------------------------------------------------
-- 5. 知识块表（Chunks - RAG 核心）
-- -----------------------------------------------------------
DROP TABLE IF EXISTS `chunks`;
CREATE TABLE `chunks` (
  `id`                  VARCHAR(36)  NOT NULL PRIMARY KEY,
  `doc_id`              VARCHAR(36)  NOT NULL COMMENT '所属文档 ID',
  `kb_id`               VARCHAR(36)  NOT NULL COMMENT '所属知识库 ID',
  `content_with_weight` MEDIUMTEXT   NOT NULL COMMENT '原始文本',
  `content_ltks`        MEDIUMTEXT   COMMENT '一级分词结果',
  `content_sm_ltks`     MEDIUMTEXT   COMMENT '细粒度分词结果',
  `title_tks`           TEXT         COMMENT '标题分词',
  `title_sm_tks`        TEXT         COMMENT '标题细粒度分词',
  `important_kwd`       TEXT         COMMENT '关键词列表（JSON）',
  `doc_type_kwd`        VARCHAR(20)  NOT NULL DEFAULT 'text' COMMENT 'text/table/image',
  `position_info`       JSON         COMMENT '文档内位置 [page, x, y, w, h]',
  `mom_id`              VARCHAR(36)  DEFAULT NULL COMMENT '父 chunk ID（子分割场景）',
  `available_int`       TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否可用',
  `vector_768`          BLOB         COMMENT '嵌入向量（768维 float32）',
  `token_count`         INT          NOT NULL DEFAULT 0 COMMENT 'token 数',
  `chunk_order`         INT          NOT NULL DEFAULT 0 COMMENT '文档内顺序',
  `created_at`          DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,

  INDEX `idx_chunk_doc` (`doc_id`),
  INDEX `idx_chunk_kb` (`kb_id`),
  INDEX `idx_chunk_available` (`available_int`),
  INDEX `idx_chunk_mom` (`mom_id`),
  CONSTRAINT `fk_chunk_doc` FOREIGN KEY (`doc_id`) REFERENCES `documents`(`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_chunk_kb` FOREIGN KEY (`kb_id`) REFERENCES `knowledge_bases`(`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识块（RAG Chunk）';

-- -----------------------------------------------------------
-- 6. 会话表
-- -----------------------------------------------------------
DROP TABLE IF EXISTS `sessions`;
CREATE TABLE `sessions` (
  `id`            VARCHAR(36)  NOT NULL PRIMARY KEY,
  `title`         VARCHAR(300) NOT NULL DEFAULT '新讨论' COMMENT '会话标题',
  `preview`       VARCHAR(500) DEFAULT '' COMMENT '最后消息预览',
  `phase`         VARCHAR(20)  NOT NULL DEFAULT 'idle' COMMENT 'idle/proposal/debate/aggregation/done',
  `model_ids`     JSON         COMMENT '参与讨论的模型 ID 列表',
  `chief_judge_id` VARCHAR(36) DEFAULT NULL COMMENT '主审官模型 ID',
  `message_count` INT          NOT NULL DEFAULT 0 COMMENT '消息数',
  `created_at`    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  INDEX `idx_session_phase` (`phase`),
  INDEX `idx_session_updated` (`updated_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='讨论会话';

-- -----------------------------------------------------------
-- 7. 会话消息表
-- -----------------------------------------------------------
DROP TABLE IF EXISTS `session_messages`;
CREATE TABLE `session_messages` (
  `id`            VARCHAR(36)  NOT NULL PRIMARY KEY,
  `session_id`    VARCHAR(36)  NOT NULL COMMENT '所属会话 ID',
  `type`          VARCHAR(10)  NOT NULL DEFAULT 'user' COMMENT 'user/ai/system',
  `model_id`      VARCHAR(36)  DEFAULT NULL COMMENT '来源模型 ID',
  `content`       MEDIUMTEXT   NOT NULL COMMENT '消息内容',
  `phase`         VARCHAR(20)  NOT NULL DEFAULT 'idle' COMMENT '所属阶段',
  `reply_to`      VARCHAR(36)  DEFAULT NULL COMMENT '回复的消息 ID',
  `round`         INT          NOT NULL DEFAULT 1 COMMENT '讨论轮次编号',
  `metadata`      JSON         COMMENT '附加元数据',
  `created_at`    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,

  INDEX `idx_msg_session` (`session_id`),
  INDEX `idx_msg_phase` (`phase`),
  INDEX `idx_msg_round` (`session_id`, `round`),
  INDEX `idx_msg_model` (`model_id`),
  CONSTRAINT `fk_msg_session` FOREIGN KEY (`session_id`) REFERENCES `sessions`(`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='会话消息';

-- -----------------------------------------------------------
-- 8. 会话-模型关联表（可选，冗余至 sessions.model_ids）
-- -----------------------------------------------------------
DROP TABLE IF EXISTS `session_model_links`;
CREATE TABLE `session_model_links` (
  `id`          VARCHAR(36) NOT NULL PRIMARY KEY,
  `session_id`  VARCHAR(36) NOT NULL,
  `model_id`    VARCHAR(36) NOT NULL,
  `role`        VARCHAR(20) NOT NULL DEFAULT 'discussant' COMMENT 'discussant/chief_judge',
  `created_at`  DATETIME    NOT NULL DEFAULT CURRENT_TIMESTAMP,

  UNIQUE KEY `uk_session_model` (`session_id`, `model_id`),
  CONSTRAINT `fk_sml_session` FOREIGN KEY (`session_id`) REFERENCES `sessions`(`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_sml_model` FOREIGN KEY (`model_id`) REFERENCES `model_configs`(`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='会话模型关联';

-- ============================================================
-- 初始数据：预置服务商
-- ============================================================
INSERT INTO `model_providers` (`id`, `name`, `icon`, `color`, `api_base`, `description`, `sort_order`) VALUES
('p-openai',    'OpenAI',       'model', '#10A37F', 'https://api.openai.com/v1',            'OpenAI 旗舰模型', 1),
('p-anthropic', 'Anthropic',    'model', '#D97706', 'https://api.anthropic.com',             'Anthropic 对话模型', 2),
('p-google',    'Google AI',    'model', '#4285F4', 'https://generativelanguage.googleapis.com/v1beta', 'Google 多模态模型', 3),
('p-deepseek',  'DeepSeek',     'model', '#8B5CF6', 'https://api.deepseek.com/v1',           '深度求索开源模型', 4),
('p-moonshot',  'Moonshot AI',  'model', '#EC4899', 'https://api.moonshot.cn/v1',           'Moonshot AI 长上下文模型', 5),
('p-zhipu',     '智谱 AI',      'model', '#1E90FF', 'https://open.bigmodel.cn/api/paas/v4', 'GLM 系列模型', 6),
('p-qwen',      '通义千问',     'model', '#FF6A00', 'https://dashscope.aliyuncs.com/compatible-mode/v1', '阿里云通义千问', 7),
('p-xunfei',    '讯飞星火',     'model', '#FF2D55', 'https://spark-api-open.xf-yun.com/v1',  '讯飞星火大模型', 8),
('p-ollama',    'Ollama',       'model', '#6C5CE7', 'http://localhost:11434/v1',             '本地开源模型', 9);

-- ============================================================
-- 初始数据：预置模型
-- ============================================================
INSERT INTO `model_configs` (`id`, `name`, `icon`, `color`, `description`, `provider_id`, `model_name`, `api_base`, `is_chief_judge`, `enabled`, `sort_order`) VALUES
('m-gpt4',      'GPT-4',       'model', '#10A37F', 'OpenAI 旗舰模型，擅长逻辑推理与代码生成',       'p-openai',    'gpt-4-turbo',    '', 0, 1, 1),
('m-claude',    'Claude 3.5',  'model', '#D97706', 'Anthropic 对话模型，擅长深度分析与安全对齐',     'p-anthropic', 'claude-3-5-sonnet', '', 1, 1, 2),
('m-gemini',    'Gemini Pro',  'model', '#4285F4', 'Google 多模态模型，擅长跨领域知识整合',          'p-google',    'gemini-pro',     '', 0, 1, 3),
('m-deepseek',  'DeepSeek',    'model', '#8B5CF6', '深度求索开源模型，擅长数学与代码推理',           'p-deepseek',  'deepseek-chat',  '', 0, 1, 4),
('m-kimi',      'Kimi',        'model', '#EC4899', 'Moonshot AI 长上下文模型，擅长长文本理解与分析',   'p-moonshot',  'moonshot-v1-8k', '', 0, 1, 5);
