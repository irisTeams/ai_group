-- Additive migration. Existing session/message content is not modified.
-- Indexes are part of CREATE TABLE IF NOT EXISTS for repeatable setup.

CREATE TABLE IF NOT EXISTS memory_items (
	id VARCHAR(36) NOT NULL,
	scope_key VARCHAR(36) NOT NULL,
	topic VARCHAR(100) NOT NULL,
	active_topic VARCHAR(100),
	kind VARCHAR(20) NOT NULL,
	content TEXT NOT NULL,
	status VARCHAR(20) NOT NULL,
	version INTEGER NOT NULL,
	sources JSON NOT NULL,
	expires_at DATETIME,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uk_memory_active_topic UNIQUE (scope_key, active_topic),
	KEY `ix_memory_items_scope_key` (`scope_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS memory_settings (
	id VARCHAR(36) NOT NULL,
	enabled BOOL NOT NULL,
	recall_history BOOL NOT NULL,
	suggest_after_run BOOL NOT NULL,
	PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS projects (
	id VARCHAR(36) NOT NULL,
	name VARCHAR(100) NOT NULL,
	profile JSON NOT NULL,
	version INTEGER NOT NULL,
	include_personal BOOL NOT NULL,
	allow_web_search BOOL NOT NULL,
	allowed_model_ids JSON NOT NULL,
	knowledge_base_ids JSON NOT NULL,
	archived BOOL NOT NULL,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS record_versions (
	id VARCHAR(36) NOT NULL,
	entity_type VARCHAR(20) NOT NULL,
	entity_id VARCHAR(36) NOT NULL,
	version INTEGER NOT NULL,
	snapshot JSON NOT NULL,
	reason VARCHAR(500) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uk_record_version UNIQUE (entity_type, entity_id, version),
	KEY `ix_record_versions_entity_id` (`entity_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS memory_suppressions (
	id VARCHAR(36) NOT NULL,
	scope_key VARCHAR(36) NOT NULL,
	session_id VARCHAR(36) NOT NULL,
	round INTEGER NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uk_memory_suppression UNIQUE (scope_key, session_id, round),
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE,
	KEY `ix_memory_suppressions_scope_key` (`scope_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS project_decisions (
	id VARCHAR(36) NOT NULL,
	project_id VARCHAR(36) NOT NULL,
	title VARCHAR(160) NOT NULL,
	payload JSON NOT NULL,
	version INTEGER NOT NULL,
	status VARCHAR(20) NOT NULL,
	sources JSON NOT NULL,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
	KEY `ix_project_decisions_project_id` (`project_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS project_sessions (
	session_id VARCHAR(36) NOT NULL,
	project_id VARCHAR(36),
	use_memory BOOL NOT NULL,
	recall_history BOOL NOT NULL,
	PRIMARY KEY (session_id),
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE,
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
	KEY `ix_project_sessions_project_id` (`project_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
