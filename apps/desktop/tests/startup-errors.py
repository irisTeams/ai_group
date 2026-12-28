"""Check startup failures with disposable invalid workspaces."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import errno
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "packages/engine"))
from app.core.startup import startup_exit_code


def check_statuses(root: Path) -> None:
    assert startup_exit_code(PermissionError(errno.EACCES, "private")) == 20
    assert startup_exit_code(OSError(errno.ENOSPC, "private")) == 21
    assert startup_exit_code(ImportError("private")) == 25
    assert startup_exit_code(OSError(errno.ENAMETOOLONG, "private")) == 26
    assert startup_exit_code(RuntimeError("private")) == 1
    with closing(sqlite3.connect(root / "locked.db")) as one, closing(sqlite3.connect(root / "locked.db", timeout=0)) as two:
        one.execute("BEGIN EXCLUSIVE")
        try:
            two.execute("PRAGMA user_version")
        except sqlite3.OperationalError as error:
            assert startup_exit_code(error) == 22
        else:
            raise AssertionError("Expected a locked database")


def check_start(entry: Path, folder: Path, expected: int, *, close_parent: bool = False) -> None:
    token = secrets.token_hex(32)
    env = {**os.environ, "AI_GROUP_DESKTOP_DATA": str(folder), "AI_GROUP_DESKTOP_TOKEN": token,
           "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    command = [str(entry)] if entry.suffix == ".exe" else [sys.executable, str(entry)]
    # Keep stdin open on a failed startup, as the Electron launcher does.
    with subprocess.Popen(command, cwd=folder.parent, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as process:
        def receive() -> bytes:
            lines = []
            for line in process.stdout:
                lines.append(line)
                if line.startswith(b"AI_GROUP_READY ") and not process.stdin.closed:
                    process.stdin.close()
            return b"".join(lines)

        with ThreadPoolExecutor(max_workers=2) as pool:
            output = pool.submit(receive)
            errors = pool.submit(process.stderr.read)
            if close_parent:
                process.stdin.close()
            try:
                status = process.wait(timeout=65)
            except subprocess.TimeoutExpired:
                process.kill()
                raise
            data = output.result() + errors.result()
            assert status == expected, (status, expected)
            assert token.encode() not in data and str(folder).encode() not in data
            assert b"Traceback" not in data
            if expected or close_parent:
                assert b"AI_GROUP_READY" not in data
            else:
                assert data.count(b"AI_GROUP_READY ") == 1


def main() -> None:
    entry = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "service.py"
    with TemporaryDirectory(prefix="ai-group-launch-") as temp:
        root = Path(temp)
        check_statuses(root)
        folder = root / "中文路径 #100% & 空格"
        folder.mkdir()
        database = folder / "workspace.db"
        with closing(sqlite3.connect(database)) as db:
            db.execute("PRAGMA user_version=999")
        original = database.read_bytes()
        check_start(entry, folder, 23)
        assert database.read_bytes() == original
        database.write_bytes(b"Not a SQLite database")
        check_start(entry, folder, 24)
        assert database.read_bytes() == b"Not a SQLite database"
        database.unlink()
        database.mkdir()
        check_start(entry, folder, 20)
        database.rmdir()
        check_start(entry, folder, 0)
        assert database.is_file() and not (root / "workspace.db").exists()
        if os.name == "nt":
            with closing(sqlite3.connect(database)) as db:
                db.execute("INSERT INTO search_configs VALUES "
                           "('default','deepseek','',?,0,'search',2,5,20,datetime('now'))", (b"invalid",))
                db.commit()
            check_start(entry, folder, 27)
            with closing(sqlite3.connect(database)) as db:
                assert db.execute("SELECT api_key FROM search_configs").fetchall() == [(b"invalid",)]
        check_start(entry, root / "early-close", 0, close_parent=True)
    print("PASS: startup recovery statuses, unchanged future and invalid workspaces, Unicode paths and early parent exit")


if __name__ == "__main__":
    main()
