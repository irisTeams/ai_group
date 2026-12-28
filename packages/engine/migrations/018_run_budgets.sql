-- Defaults are captured at acceptance; credentials and prompts never enter usage rows.
CREATE TABLE IF NOT EXISTS budget_settings (
    id VARCHAR(36) NOT NULL PRIMARY KEY,
    max_model_calls INT NOT NULL DEFAULT 40,
    max_search_calls INT NOT NULL DEFAULT 12,
    max_total_tokens INT NOT NULL DEFAULT 200000,
    max_output_tokens INT NOT NULL DEFAULT 4096,
    max_response_models INT NOT NULL DEFAULT 3
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS run_usage (
    id VARCHAR(36) NOT NULL PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL,
    model_id VARCHAR(36) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    phase VARCHAR(24) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'running',
    estimated_input_tokens INT NOT NULL DEFAULT 0,
    output_limit INT NOT NULL DEFAULT 0,
    input_tokens INT NULL,
    output_tokens INT NULL,
    elapsed_ms INT NULL,
    reason VARCHAR(200) NULL,
    created_at DATETIME NOT NULL,
    finished_at DATETIME NULL,
    INDEX ix_run_usage_run_id (run_id),
    CONSTRAINT fk_run_usage_run FOREIGN KEY (run_id) REFERENCES research_runs(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
