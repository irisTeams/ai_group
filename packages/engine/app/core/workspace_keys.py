"""Protect local API credentials for the Windows account running the workspace."""
import ctypes
from functools import lru_cache

from sqlalchemy import String, TypeDecorator

from app.core.workspace import (
    KEY_TABLES, PROTECTED_VERSION, WORKSPACE_VERSION, WorkspaceBusyError, WorkspaceKeyError,
)


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


@lru_cache(maxsize=1)
def _functions():
    # Only load system DLLs. Keep other platforms and the MySQL service independent of DPAPI.
    system32 = 0x800
    crypt = ctypes.WinDLL("crypt32.dll", winmode=system32)
    kernel = ctypes.WinDLL("kernel32.dll", winmode=system32)
    blob = ctypes.POINTER(_DataBlob)
    for function in (crypt.CryptProtectData, crypt.CryptUnprotectData):
        function.argtypes = [blob, ctypes.c_void_p, blob, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, blob]
        function.restype = ctypes.c_int
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    return crypt, kernel.LocalFree


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    crypt, free = _functions()
    function = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    buffer = ctypes.create_string_buffer(data)
    source = _DataBlob(len(data), ctypes.addressof(buffer))
    output = _DataBlob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN only. Machine-wide protection would allow other users to read keys.
        if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
            raise WorkspaceKeyError()
        if not output.data or not output.size:
            raise WorkspaceKeyError()
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(source.data, 0, source.size)
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            free(output.data)


def _protect(value: str) -> bytes:
    try:
        return _dpapi(value.encode("utf-8"), protect=True)
    except (OSError, UnicodeError) as error:
        raise WorkspaceKeyError() from error


def _read(value: bytes) -> str:
    if not isinstance(value, bytes) or not value:
        raise WorkspaceKeyError()
    try:
        return _dpapi(value, protect=False).decode("utf-8")
    except (OSError, UnicodeError) as error:
        raise WorkspaceKeyError() from error


class ApiKey(TypeDecorator):
    """SQLite stores protected values as BLOBs, distinguishable from any legacy text."""

    impl = String(512)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if dialect.name == "sqlite" and WORKSPACE_VERSION == PROTECTED_VERSION and value not in (None, ""):
            if not isinstance(value, str):
                raise WorkspaceKeyError()
            return _protect(value)
        return value

    def process_result_value(self, value, dialect):
        if dialect.name != "sqlite" or value == "" or value is None:
            return value
        if WORKSPACE_VERSION == PROTECTED_VERSION:
            return _read(value)
        if isinstance(value, bytes):
            raise WorkspaceKeyError()
        return value


async def upgrade_keys(connection, version: int, *, existing: bool) -> bool:
    """Validate all four stores before startup. Key writes and the version change share one transaction."""
    for table in KEY_TABLES:
        rows = await connection.exec_driver_sql(f"SELECT id, api_key FROM {table} WHERE api_key != ''")
        updates = []
        for row_id, value in rows:
            if version < PROTECTED_VERSION and isinstance(value, str):
                encrypted = _protect(value)
                if _read(encrypted) != value:
                    raise WorkspaceKeyError()
                updates.append((encrypted, row_id))
            else:
                _read(value)
        if updates:
            await connection.exec_driver_sql(f"UPDATE {table} SET api_key = ? WHERE id = ?", updates)
    # A previous client may have left deleted keys on free pages, even if all current keys are empty.
    if existing and version < PROTECTED_VERSION:
        await connection.exec_driver_sql("CREATE TABLE IF NOT EXISTS pending_key_cleanup (id INTEGER PRIMARY KEY)")
        return True
    marker = await connection.exec_driver_sql("SELECT 1 FROM sqlite_schema WHERE name='pending_key_cleanup'")
    return bool(marker.scalar())


async def clean_old_pages(connection) -> None:
    """Rebuild once, after the encrypted transaction commits. Resume on interruption."""
    await connection.exec_driver_sql("VACUUM")
    checkpoint = await connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    if checkpoint.scalar() != 0:
        raise WorkspaceBusyError()
    await connection.exec_driver_sql("DROP TABLE pending_key_cleanup")
