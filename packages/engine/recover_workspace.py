"""Copy an offline workspace without requiring access to its saved API keys."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys

from app.core.workspace import (
    KEY_TABLES, PORTABLE_VERSION, PROTECTED_VERSION, WorkspaceBusyError, active_workspace,
)


def _private_folder(path: Path) -> None:
    if os.name != "nt" or sys.version_info >= (3, 12, 4):
        path.mkdir(mode=0o700)
        return
    # Earlier Windows builds of Python 3.12 ignore mkdir's mode. Give the owner,
    # administrators and the system access before writing any workspace data.
    import ctypes
    from ctypes import wintypes

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL)]

    security = ctypes.WinDLL("advapi32.dll", winmode=0x800)
    kernel = ctypes.WinDLL("kernel32.dll", winmode=0x800)
    descriptor = ctypes.c_void_p()
    acl = "D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)"
    if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW(acl, 1, ctypes.byref(descriptor), None):
        raise PermissionError()
    try:
        attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        if not kernel.CreateDirectoryW(str(path), ctypes.byref(attributes)):
            raise PermissionError()
    finally:
        kernel.LocalFree(descriptor)


def _snapshot(source: Path, target: Path) -> None:
    def check_lock(status: int, remaining: int, total: int) -> None:
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise WorkspaceBusyError()

    # A read-only SQLite backup includes committed WAL frames. The scratch database
    # is private to this connection and SQLite discards it on close.
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original, \
            closing(sqlite3.connect("")) as copy:
        original.backup(copy, progress=check_lock)
        copy.execute("PRAGMA trusted_schema=OFF")
        copy.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
        version = copy.execute("PRAGMA user_version").fetchone()[0]
        tables = {name for name, in copy.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if not 0 <= version <= PROTECTED_VERSION or not {"sessions", "model_configs"} <= tables:
            raise ValueError("请选择受支持的 AI Group 工作区。")
        copy.execute("PRAGMA secure_delete=ON")
        for table in KEY_TABLES:
            if table in tables:
                copy.execute(f"UPDATE {table} SET api_key = ''")
        copy.execute("DROP TABLE IF EXISTS pending_key_cleanup")
        copy.execute(f"PRAGMA user_version={min(version, PORTABLE_VERSION)}")
        copy.commit()
        # Rebuild from live rows so previously deleted keys and unallocated pages
        # cannot be copied through. Document originals and attachments are BLOBs.
        copy.execute("VACUUM INTO ?", (str(target),))
    with closing(sqlite3.connect(target.as_uri() + "?immutable=1", uri=True)) as check:
        check.execute("PRAGMA trusted_schema=OFF")
        if check.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("副本未通过完整性检查。")
        for table in KEY_TABLES:
            if table in tables and check.execute(f"SELECT 1 FROM {table} WHERE api_key IS NOT '' LIMIT 1").fetchone():
                raise ValueError("副本未通过密钥检查。")


def recover_workspace(source: Path, destination: Path) -> None:
    source = source.resolve(strict=True)
    destination = destination.resolve()
    if destination == source or source in destination.parents or destination.exists():
        raise ValueError("请选择原工作区以外的新目录。")
    database = source / "workspace.db"
    if not database.is_file() or any((source / ("workspace.db" + suffix)).is_symlink()
                                     for suffix in ("", "-wal", "-shm", "-journal")):
        raise ValueError("所选目录缺少可用的工作区数据库。")
    if active_workspace(source) is not None:
        raise WorkspaceBusyError()
    destination.parent.mkdir(parents=True, exist_ok=True)
    _private_folder(destination)
    pending = destination / "workspace.db.part"
    try:
        pending.touch(mode=0o600, exist_ok=False)
        _snapshot(database, pending)
        os.rename(pending, destination / "workspace.db")
    except BaseException:
        pending.unlink(missing_ok=True)
        destination.rmdir()
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="从已关闭的 AI Group 工作区恢复副本，移除副本中的 API 密钥。")
    parser.add_argument("source", type=Path, help="包含 workspace.db 的原工作区目录")
    parser.add_argument("destination", type=Path, help="用于存放副本的新目录")
    args = parser.parse_args()
    try:
        recover_workspace(args.source, args.destination)
    except WorkspaceBusyError:
        print("请关闭使用此工作区的 AI Group 后重试。", file=sys.stderr)
    except ValueError as error:
        print(error, file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("恢复失败，请检查数据库、目录权限和可用空间。", file=sys.stderr)
    else:
        print("已恢复副本。请在新工作区重新填写 API 密钥。")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
