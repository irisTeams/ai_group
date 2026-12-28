-- Additive upgrade. Application startup also applies these changes idempotently.
SET @has_limits = (SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'budget_settings' AND COLUMN_NAME = 'enforce_limits');
SET @migration = IF(@has_limits = 0,
  'ALTER TABLE budget_settings ADD COLUMN enforce_limits BOOLEAN NOT NULL DEFAULT TRUE', 'SELECT 1');
PREPARE attachment_upgrade FROM @migration;
EXECUTE attachment_upgrade;
DEALLOCATE PREPARE attachment_upgrade;
ALTER TABLE chat_attachments MODIFY COLUMN text LONGTEXT NOT NULL;
CREATE TABLE IF NOT EXISTS attachment_indexes (
    attachment_id VARCHAR(36) NOT NULL PRIMARY KEY,
    fingerprint VARCHAR(64) NOT NULL,
    vectors LONGBLOB NOT NULL,
    chunk_count INTEGER NOT NULL,
    FOREIGN KEY (attachment_id) REFERENCES chat_attachments(id) ON DELETE CASCADE
);
