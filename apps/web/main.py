"""Run AI Group in a browser using an independent local SQLite workspace."""
import argparse
import asyncio
from contextlib import closing, redirect_stdout
import errno
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import secrets
import socket
import sys
from threading import Thread
import time
from typing import TextIO
import webbrowser

if not getattr(sys, "frozen", False):
    ROOT = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(ROOT / "packages/engine"))

from app.core.assets import workspace_available
from app.core.startup import startup_exit_code
from app.core.workspace import WorkspaceBusyError, WorkspaceLease, active_workspace, workspace_lock

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
_ERRORS = {
    20: "无法写入工作区，请检查数据目录和访问权限。",
    21: "磁盘空间不足，请腾出空间后重试。",
    22: "工作区正被占用，请关闭使用该目录的程序后重试。",
    23: "这份数据由新版 AI Group 保存，请更新后再打开。",
    24: "本地数据库无法读取，请先备份数据目录。",
    25: "应用文件不完整，请检查安装文件和依赖。",
    26: "文件路径太长，请使用更短的数据目录。",
    27: "无法使用工作区密钥，请用原电脑上的 Windows 账户打开，或恢复不含密钥的副本。",
}


class LaunchError(RuntimeError):
    """A short user-facing diagnostic with no system paths or server output."""


def default_folder() -> Path:
    if sys.platform == "win32":
        base = Path(os.getenv("APPDATA") or Path.home() / "AppData/Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
        if not base.is_absolute():
            base = Path.home() / ".local/share"
    return base / "AI Group Web" / "workspace"


def _prepare(folder: Path) -> Path:
    # The database settings and engine are initialized during their first import.
    # Select SQLite first. The local server must never load the developer .env.
    os.environ.update(AI_GROUP_DESKTOP_DATA=str(folder), DEBUG="false", APP_NAME="AI Group Web")
    os.environ.pop("AI_GROUP_DESKTOP_TOKEN", None)
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        frontend = Path(bundle) / "frontend"
        os.environ["TIKTOKEN_CACHE_DIR"] = str(Path(bundle) / "token-cache")
    else:
        frontend = ROOT / "packages/workspace/dist"
        cache = ROOT / "build/token-cache"
        if cache.is_dir():
            os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(cache))
    if not workspace_available(frontend):
        raise LaunchError("应用文件不完整，请重新解压 Web 版。" if bundle else "请先运行 python manage.py build workspace。")
    os.chdir(folder)
    return frontend


def _bind(port: int) -> socket.socket:
    stream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            stream.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            stream.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        stream.bind((HOST, port))
        stream.listen()
        stream.setblocking(False)
        return stream
    except BaseException:
        stream.close()
        raise


def local_listener(port: int | None) -> socket.socket:
    try:
        return _bind(DEFAULT_PORT if port is None else port)
    except OSError as error:
        if error.errno not in (errno.EADDRINUSE, errno.EACCES) and getattr(error, "winerror", 0) not in (10013, 10048):
            raise
        if port is not None:
            raise LaunchError(f"端口 {port} 已被占用或不可用，请指定其他端口。") from None
        print(f"默认端口 {DEFAULT_PORT} 不可用，已改用空闲端口。", flush=True)
        return _bind(0)


def _verified(record: dict) -> bool:
    # No system proxy, cookies, redirects or URLs supplied by another process.
    # Do not send the expected ID to a potentially unrelated listener.
    try:
        with closing(HTTPConnection(HOST, record["port"], timeout=1.5)) as client:
            client.request("GET", "/_instance")
            with client.getresponse() as response:
                if response.status != 200:
                    return False
                return json.loads(response.read(512)) == {"instance_id": record["instance_id"]}
    except (HTTPException, OSError, ValueError):
        return False


def existing_web(folder: Path) -> dict | None:
    # A second double-click can arrive while the first process imports the
    # application. Wait for its listener, never compete for the same database.
    deadline = time.monotonic() + 60
    while True:
        record = active_workspace(folder)
        if record is None or record.get("owner") == "desktop":
            return None
        if "port" in record:
            if not _verified(record) or active_workspace(folder) != record:
                raise WorkspaceBusyError()
            return record
        if time.monotonic() >= deadline:
            raise WorkspaceBusyError()
        time.sleep(.12)


def _stop_file(folder: Path, instance_id: str) -> Path:
    return folder / (".ai-group-web-stop-" + instance_id)


def stop_web(folder: Path) -> None:
    record = existing_web(folder)
    if not record:
        print("此工作区没有运行中的 AI Group Web。")
        return
    # Only the verified Web owner observes this per-launch local signal.
    # There is deliberately no HTTP shutdown endpoint or PID-based kill.
    signal = _stop_file(folder, record["instance_id"])
    try:
        signal.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        pass  # A concurrent request has already signalled this exact instance.
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if active_workspace(folder) != record:
            print("AI Group Web 已停止。")
            return
        time.sleep(.12)
    raise LaunchError("服务仍在关闭，请稍后重试。")


def _announce(port: int, *, reused: bool = False, output: TextIO | None = None) -> str:
    url = f"http://{HOST}:{port}/"
    output = output or sys.stdout
    print(("已在运行 " if reused else "AI Group Web ") + url, file=output, flush=True)
    if not reused:
        print("按 Ctrl+C 关闭服务。", file=output, flush=True)
    if not output.isatty():
        print("AI_GROUP_WEB_READY " + json.dumps({"port": port}), file=output, flush=True)
    return url


def _open_browser(url: str, output: TextIO | None = None) -> None:
    try:
        if webbrowser.open(url):
            return
    except (OSError, webbrowser.Error):
        pass
    print("请在浏览器中打开上方地址。", file=output, flush=True)


async def serve(frontend: Path, folder: Path, sock: socket.socket, lease: WorkspaceLease, *,
                browse: bool, output: TextIO | None, published_port: int | None = None) -> int:
    import uvicorn
    from app.core.browser_app import create_browser_app

    port = published_port or sock.getsockname()[1]
    instance_id = secrets.token_hex(16)
    application = create_browser_app(frontend, port, instance_id)
    failure = 1

    async def run_app(scope, receive, send):
        nonlocal failure
        if scope["type"] != "lifespan":
            return await application(scope, receive, send)
        try:
            await application(scope, receive, send)
        except Exception as error:
            failure = startup_exit_code(error)
            raise

    config = uvicorn.Config(run_app, host=HOST, port=port, loop="asyncio", http="h11", ws="none",
                            lifespan="on", proxy_headers=False, access_log=False, server_header=False,
                            log_level="critical", timeout_graceful_shutdown=6)
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    signal = _stop_file(folder, instance_id)
    try:
        while not server.started and not task.done():
            await asyncio.sleep(.05)
        if not server.started or task.done():
            return failure
        lease.publish(port, instance_id)
        url = _announce(port, output=output)
        if browse:
            # A slow browser launcher must not block service shutdown.
            Thread(target=_open_browser, args=(url, output), daemon=True).start()
        while not task.done() and not signal.exists():
            await asyncio.wait((task,), timeout=.4)
        return 0
    finally:
        server.should_exit = True
        try:
            await task
        finally:
            signal.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="在本机浏览器中使用 AI Group")
    parser.add_argument("--data-dir", type=Path, help="工作区目录，优先于 AI_GROUP_WEB_DATA")
    parser.add_argument("--port", type=int, help=f"本机端口，默认 {DEFAULT_PORT}，0 表示自动分配")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--stop", action="store_true", help="关闭这个工作区的独立 Web 服务")
    args = parser.parse_args(argv)
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("端口应为 0 到 65535 之间的整数")
    try:
        configured = args.data_dir or os.getenv("AI_GROUP_WEB_DATA")
        folder = (Path(configured).expanduser() if configured else default_folder()).resolve()
        if args.stop:
            stop_web(folder)
            return 0
        try:
            with workspace_lock(folder, owner="web") as lease:
                frontend = _prepare(folder)
                with local_listener(args.port) as sock, open(os.devnull, "w", encoding="utf8") as sink:
                    # Keep the shared API's lifecycle output out of the user console.
                    console = sys.stdout
                    with redirect_stdout(sink):
                        code = asyncio.run(serve(frontend, folder, sock, lease, browse=not args.no_browser, output=console))
        except WorkspaceBusyError:
            record = existing_web(folder)
            if not record:
                owner = active_workspace(folder)
                if owner and owner.get("owner") == "desktop":
                    print("此工作区已在桌面打开。请在“设置 → 桌面应用”中选择“在浏览器打开”。", file=sys.stderr)
                    return 22
                raise
            url = _announce(record["port"], reused=True)
            if not args.no_browser:
                _open_browser(url)
            return 0
    except KeyboardInterrupt:
        return 0
    except LaunchError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (NotADirectoryError, FileExistsError):
        code = 20
    except Exception as error:
        code = startup_exit_code(error)
    if code:
        print(_ERRORS.get(code, "AI Group Web 启动失败，请检查本地文件后重试。"), file=sys.stderr)
    else:
        print("AI Group Web 已停止。")
    return code


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    for stream in (sys.stdout, sys.stderr):
        if stream and not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
