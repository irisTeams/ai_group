-- Additive upgrade; successful document extraction is private workspace data.
-- Application startup also creates this table idempotently.
CREATE TABLE IF NOT EXISTS attachment_read_cache (
    attachment_id VARCHAR(36) NOT NULL,
    cache_key VARCHAR(64) NOT NULL,
    content LONGTEXT NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (attachment_id, cache_key),
    FOREIGN KEY (attachment_id) REFERENCES chat_attachments(id) ON DELETE CASCADE
);
