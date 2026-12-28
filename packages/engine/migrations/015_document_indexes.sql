-- Durable original files and ingestion state. Existing document/chunk rows are preserved.
-- Legacy documents remain searchable by keywords; re-upload to enable file-based rebuilds.
CREATE TABLE IF NOT EXISTS document_indexes (
    doc_id VARCHAR(36) NOT NULL,
    source MEDIUMBLOB NOT NULL,
    content_hash VARCHAR(64) NOT NULL,
    version INTEGER NOT NULL,
    stage VARCHAR(24) NOT NULL,
    chunk_tokens INTEGER NOT NULL,
    metadata JSON NOT NULL,
    embedding JSON NOT NULL,
    error TEXT NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (doc_id),
    FOREIGN KEY (doc_id) REFERENCES documents (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
