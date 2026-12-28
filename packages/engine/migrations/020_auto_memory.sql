-- Additive, repeatable upgrade. Application startup also applies this policy.
SET @has_policy = (SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'memory_settings'
    AND COLUMN_NAME = 'capture_policy_version');
SET @migration = IF(@has_policy = 0,
  'ALTER TABLE memory_settings ADD COLUMN capture_policy_version INTEGER NOT NULL DEFAULT 0',
  'SELECT 1');
PREPARE policy_upgrade FROM @migration;
EXECUTE policy_upgrade;
DEALLOCATE PREPARE policy_upgrade;
UPDATE memory_settings SET suggest_after_run = 1 WHERE capture_policy_version = 0 AND enabled = 1;
UPDATE memory_settings SET capture_policy_version = 1 WHERE capture_policy_version = 0;
