"""Desktop loopback service."""
import asyncio
import json
import os
from pathlib import Path
import socket
import sys
import threading

if not getattr(sys, "frozen", False):
    ROOT = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(ROOT / "packages/engine"))

from app.core.startup import startup_exit_code
from app.core.workspace import workspace_lock


async def _serve(folder: Path, token: str):
    os.environ["DEBUG"] = "false"
    os.chdir(folder)
    cache = (Path(sys._MEIPASS) if getattr(sys, "frozen", False) else ROOT / "build") / "token-cache"
    if cache.is_dir():
        os.environ["TIKTOKEN_CACHE_DIR"] = str(cache)
    # Warm native parsers before the stdin watcher to avoid a Windows startup deadlock.
    from app.services.parser.runtime import warm_file_parsers
    warm_file_parsers()
    import uvicorn
    from app.core.browser_app import WorkspaceBrowser
    from app.main import create_app

    frontend = (Path(sys.executable).resolve().parents[1] / "frontend" if getattr(sys, "frozen", False)
                else ROOT / "packages/workspace/dist")
    application = WorkspaceBrowser(create_app(), frontend, desktop_token=token)
    failure = 1

    async def run_app(scope, receive, send):
        nonlocal failure
        if scope["type"] != "lifespan":
            return await application(scope, receive, send)
        # Save the exit code before the ASGI server handles the startup failure.
        async def status(event):
            # Failure messages may include full tracebacks and private paths.
            if event["type"] in ("lifespan.startup.failed", "lifespan.shutdown.failed"):
                event = {"type": event["type"]}
            await send(event)

        try:
            await application(scope, receive, status)
        except Exception as error:
            failure = startup_exit_code(error)
            raise

    server = uvicorn.Server(uvicorn.Config(run_app, host="127.0.0.1", port=0, lifespan="on",
        proxy_headers=False, server_header=False, ws="none",
        log_level="warning", access_log=False, timeout_graceful_shutdown=6))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.setblocking(False)

    parent_closed = threading.Event()

    def watch_parent():
        # EOF also covers a parent crash.
        try:
            for _ in sys.stdin:
                pass
        except OSError:
            pass  # A broken pipe is equivalent to EOF.
        parent_closed.set()
        # Setting should_exit before startup finishes skips database cleanup.
        if server.started:
            server.should_exit = True

    threading.Thread(target=watch_parent, daemon=True).start()
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started and not task.done():
        await asyncio.sleep(.05)
    if parent_closed.is_set():
        server.should_exit = True
    elif server.started:
        print("AI_GROUP_READY " + json.dumps({"port": sock.getsockname()[1]}), flush=True)
    await task
    if not server.started:
        raise SystemExit(failure)


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    try:
        data_dir = os.environ.get("AI_GROUP_DESKTOP_DATA")
        token = os.environ.get("AI_GROUP_DESKTOP_TOKEN", "")
        if not data_dir or len(token) < 32:
            raise RuntimeError("Desktop launch context required")
        folder = Path(data_dir).resolve()
        with workspace_lock(folder):
            asyncio.run(_serve(folder, token))
    except Exception as error:
        raise SystemExit(startup_exit_code(error)) from None
