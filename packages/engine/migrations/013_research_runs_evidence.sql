-- Additive migration. Existing session/message content is not modified.
-- Indexes are part of CREATE TABLE IF NOT EXISTS for repeatable setup.

CREATE TABLE IF NOT EXISTS search_configs (
	id VARCHAR(36) NOT NULL,
	provider VARCHAR(32) NOT NULL,
	api_base VARCHAR(512) NOT NULL,
	api_key VARCHAR(512) NOT NULL,
	enabled BOOL NOT NULL,
	search_engine VARCHAR(64) NOT NULL,
	max_queries_per_model INTEGER NOT NULL,
	max_results INTEGER NOT NULL,
	timeout_seconds INTEGER NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS research_runs (
	id VARCHAR(36) NOT NULL,
	session_id VARCHAR(36) NOT NULL,
	round INTEGER NOT NULL,
	mode VARCHAR(20) NOT NULL,
	status VARCHAR(20) NOT NULL,
	question TEXT NOT NULL,
	options JSON NOT NULL,
	context_snapshot JSON NOT NULL,
	stats JSON NOT NULL,
	error TEXT,
	created_at DATETIME NOT NULL,
	finished_at DATETIME,
	PRIMARY KEY (id),
	CONSTRAINT uk_research_run_round UNIQUE (session_id, round),
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE,
	KEY `ix_research_runs_session_id` (`session_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS run_events (
	id INTEGER NOT NULL AUTO_INCREMENT,
	run_id VARCHAR(36) NOT NULL,
	sequence INTEGER NOT NULL,
	payload JSON NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uk_run_event_sequence UNIQUE (run_id, sequence),
	FOREIGN KEY(run_id) REFERENCES research_runs (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS search_traces (
	id VARCHAR(36) NOT NULL,
	run_id VARCHAR(36) NOT NULL,
	model_id VARCHAR(36) NOT NULL,
	message_id VARCHAR(36),
	phase VARCHAR(20) NOT NULL,
	query VARCHAR(500) NOT NULL,
	provider VARCHAR(32) NOT NULL,
	status VARCHAR(20) NOT NULL,
	error VARCHAR(500),
	result_count INTEGER NOT NULL,
	elapsed_ms INTEGER,
	created_at DATETIME NOT NULL,
	finished_at DATETIME,
	PRIMARY KEY (id),
	FOREIGN KEY(run_id) REFERENCES research_runs (id) ON DELETE CASCADE,
	KEY `ix_search_traces_run_id` (`run_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS evidence_items (
	id VARCHAR(36) NOT NULL,
	run_id VARCHAR(36) NOT NULL,
	search_id VARCHAR(36),
	model_id VARCHAR(36) NOT NULL,
	kind VARCHAR(20) NOT NULL,
	title VARCHAR(500) NOT NULL,
	url TEXT NOT NULL,
	excerpt TEXT NOT NULL,
	published_at VARCHAR(100),
	retrieved_at DATETIME NOT NULL,
	content_hash VARCHAR(64) NOT NULL,
	locator JSON NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(run_id) REFERENCES research_runs (id) ON DELETE CASCADE,
	FOREIGN KEY(search_id) REFERENCES search_traces (id) ON DELETE CASCADE,
	KEY `idx_evidence_run_model` (`run_id`, `model_id`),
	KEY `ix_evidence_items_run_id` (`run_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
