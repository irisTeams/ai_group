-- Async first-question titles. Existing session titles/messages remain untouched.
CREATE TABLE IF NOT EXISTS session_title_jobs (
    session_id VARCHAR(36) NOT NULL,
    question_id VARCHAR(36) NULL,
    model_id VARCHAR(36) NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    attempts INT NOT NULL DEFAULT 0,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (session_id),
    CONSTRAINT fk_session_title_session FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
