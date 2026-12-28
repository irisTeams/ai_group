"""Legacy memory defaults migrate once without discarding opt-outs or records."""
import unittest
from sqlalchemy.ext.asyncio import create_async_engine
from app.core.memory_schema import upgrade_memory_policy


class MemoryUpgradeTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_settings_upgrade_once_and_preserve_disabled_memory(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as conn:
                await conn.exec_driver_sql("CREATE TABLE memory_settings (id TEXT PRIMARY KEY, enabled BOOL, suggest_after_run BOOL)")
                await conn.exec_driver_sql("INSERT INTO memory_settings VALUES ('default', 1, 0), ('disabled', 0, 0)")
                await upgrade_memory_policy(conn)
                rows = (await conn.exec_driver_sql("SELECT id, enabled, suggest_after_run, capture_policy_version FROM memory_settings ORDER BY id")).all()
                self.assertEqual([tuple(row) for row in rows], [("default", 1, 1, 1), ("disabled", 0, 0, 1)])
                await conn.exec_driver_sql("UPDATE memory_settings SET suggest_after_run = 0 WHERE id = 'default'")
                await upgrade_memory_policy(conn)
                self.assertEqual((await conn.exec_driver_sql("SELECT suggest_after_run FROM memory_settings WHERE id = 'default'")).scalar(), 0)
        finally:
            await engine.dispose()
