"""Public exit codes for local application launchers. No settings at import time."""
import errno
import sqlite3

from app.core.workspace import NewerWorkspaceError, WorkspaceBusyError, WorkspaceKeyError


def startup_exit_code(error: BaseException) -> int:
    """Send only a fixed status to the launcher, never database or filesystem details."""
    # The shared ASGI lifespan deliberately wraps database errors. Check the
    # original typed cause locally, without re-serializing its message.
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, WorkspaceBusyError):
            return 22
        if isinstance(error, NewerWorkspaceError):
            return 23
        if isinstance(error, WorkspaceKeyError):
            return 27
        if isinstance(error, sqlite3.Error):
            code = getattr(error, "sqlite_errorcode", 0) & 0xFF
            if code in (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM, sqlite3.SQLITE_CANTOPEN):
                return 20
            if code == sqlite3.SQLITE_FULL:
                return 21
            if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                return 22
            if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                return 24
        if isinstance(error, OSError):
            if error.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
                return 20
            if error.errno == errno.ENOSPC:
                return 21
            if error.errno == errno.ENAMETOOLONG or getattr(error, "winerror", None) == 206:
                return 26
        if isinstance(error, ImportError):
            return 25
        error = error.__cause__ or error.__context__
    return 1
