"""Local SQLite workspace compatibility and exclusive single-process ownership."""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import re
import stat
from typing import BinaryIO, Iterator

PORTABLE_VERSION = 4
PROTECTED_VERSION = 5
WORKSPACE_VERSION = PROTECTED_VERSION if os.name == "nt" else PORTABLE_VERSION
KEY_TABLES = ("model_configs", "embedding_configs", "rerank_configs", "search_configs")
_LOCK_NAME = ".ai-group.lock"
_INSTANCE_ID = re.compile(r"[A-Za-z0-9_-]{16,128}")


class NewerWorkspaceError(RuntimeError):
    """The current desktop build cannot open a more recent workspace."""


class WorkspaceBusyError(RuntimeError):
    """Another desktop or web process owns this workspace."""


class WorkspaceKeyError(RuntimeError):
    """The local account cannot protect or read a workspace credential."""


def _open_lock(folder: Path, *, create: bool) -> BinaryIO:
    path = folder / _LOCK_NAME
    if path.is_symlink():
        raise PermissionError(errno.EPERM, "Invalid workspace lock")
    flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags | os.O_CREAT if create else flags, 0o600)
    stream = os.fdopen(fd, "r+b", buffering=0)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        stream.close()
        raise PermissionError(errno.EPERM, "Invalid workspace lock")
    return stream


def _acquire(stream: BinaryIO) -> bool:
    # Closing the handle releases either lock, including on process death.
    # Never unlink a live lock file: a new inode would permit a second writer.
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise
    return True


class WorkspaceLease:
    def __init__(self, stream: BinaryIO, owner: str):
        self._stream = stream
        self._owner = owner
        self._write({"owner": owner})

    def _write(self, record: dict) -> None:
        # Byte zero is exclusively locked on Windows. Readers use only the
        # bounded public record after it. It never contains session secrets.
        self._stream.seek(1)
        self._stream.write(json.dumps(record, separators=(",", ":")).encode("ascii"))
        self._stream.truncate()

    def publish(self, port: int, instance_id: str) -> None:
        if type(port) is not int or not 1 <= port <= 65535 or not _INSTANCE_ID.fullmatch(instance_id):
            raise ValueError("Invalid local instance")
        self._write({"owner": self._owner, "port": port, "instance_id": instance_id})


@contextmanager
def workspace_lock(folder: Path, *, owner: str = "desktop") -> Iterator[WorkspaceLease]:
    """Hold through complete server shutdown. A stale file alone is not a lock."""
    if owner not in ("desktop", "web"):
        raise ValueError("Unknown workspace owner")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _open_lock(folder, create=True) as stream:
        if not _acquire(stream):
            raise WorkspaceBusyError()
        try:
            yield WorkspaceLease(stream, owner)
        finally:
            stream.truncate(1)


def active_workspace(folder: Path) -> dict | None:
    """None means idle, {} means locked with startup information still pending."""
    try:
        stream = _open_lock(folder, create=False)
    except FileNotFoundError:
        return None
    with stream:
        if _acquire(stream):
            return None
        stream.seek(1)
        try:
            record = json.loads(stream.read(512))
        except (ValueError, UnicodeError):
            return {}
    if not isinstance(record, dict) or record.get("owner") not in ("desktop", "web"):
        return {}
    port, ident = record.get("port"), record.get("instance_id")
    if type(port) is not int or not 1 <= port <= 65535 or not isinstance(ident, str) or not _INSTANCE_ID.fullmatch(ident):
        return {"owner": record["owner"]}
    return {"owner": record["owner"], "port": port, "instance_id": ident}
