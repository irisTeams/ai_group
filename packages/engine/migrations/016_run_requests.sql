-- Durable start receipts; keep one logical send tied to one run.
CREATE TABLE IF NOT EXISTS run_requests (
    session_id VARCHAR(36) NOT NULL,
    request_id VARCHAR(36) NOT NULL,
    run_id VARCHAR(36) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    response JSON NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (session_id, request_id),
    CONSTRAINT fk_run_request_session FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
    CONSTRAINT fk_run_request_run FOREIGN KEY (run_id) REFERENCES research_runs(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
