"""Additive file-reading upgrade; preserve saved budgets and existing attachments."""
from sqlalchemy import inspect


async def upgrade_attachment_reading(connection):
    columns = await connection.run_sync(
        lambda conn: {column['name'] for column in inspect(conn).get_columns('budget_settings')})
    if 'enforce_limits' not in columns:
        await connection.exec_driver_sql(
            'ALTER TABLE budget_settings ADD COLUMN enforce_limits BOOLEAN NOT NULL DEFAULT 1')
    if connection.dialect.name == 'mysql':
        column_type = await connection.run_sync(lambda conn: next(
            str(column['type']).upper() for column in inspect(conn).get_columns('chat_attachments')
            if column['name'] == 'text'))
        if column_type != 'LONGTEXT':
            await connection.exec_driver_sql('ALTER TABLE chat_attachments MODIFY COLUMN text LONGTEXT NOT NULL')
