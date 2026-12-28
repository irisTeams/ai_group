-- Additive only. Original files remain in the local workspace database.
CREATE TABLE IF NOT EXISTS chat_attachments (
    id VARCHAR(36) PRIMARY KEY,
    message_id VARCHAR(36) NULL,
    filename VARCHAR(400) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    mime_type VARCHAR(100) NOT NULL,
    size INT NOT NULL,
    data LONGBLOB NOT NULL,
    text MEDIUMTEXT NOT NULL,
    created_at DATETIME NOT NULL,
    INDEX ix_chat_attachments_message_id (message_id),
    FOREIGN KEY (message_id) REFERENCES session_messages(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
