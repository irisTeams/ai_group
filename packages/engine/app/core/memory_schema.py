"""Additive memory policy upgrade shared by MySQL and desktop SQLite."""
from sqlalchemy import inspect


async def upgrade_memory_policy(connection):
    columns = await connection.run_sync(
        lambda conn: {column["name"] for column in inspect(conn).get_columns("memory_settings")}
    )
    if "capture_policy_version" not in columns:
        await connection.exec_driver_sql(
            "ALTER TABLE memory_settings ADD COLUMN capture_policy_version INTEGER NOT NULL DEFAULT 0"
        )
    # Upgrade the old default once. Later opt-outs survive every restart.
    # A disabled global memory switch is preserved.
    await connection.exec_driver_sql(
        "UPDATE memory_settings SET suggest_after_run = 1 "
        "WHERE capture_policy_version = 0 AND enabled = 1"
    )
    await connection.exec_driver_sql(
        "UPDATE memory_settings SET capture_policy_version = 1 WHERE capture_policy_version = 0"
    )
