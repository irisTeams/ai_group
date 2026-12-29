"""Serve the browser workspace behind Compose's loopback port mapping."""
import argparse
import asyncio
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import socket
import sys

from apps.web import main as web


def published_port(value: str) -> int:
    if value.isascii() and value.isdecimal() and len(value) <= 5:
        port = int(value)
        if 1 <= port <= 65535:
            return port
    raise ValueError("AI_GROUP_PORT 应为 1 到 65535 之间的整数")


def healthy(port: int) -> bool:
    # Follow the browser's session flow without exposing a separate public probe.
    headers = {"Host": f"{web.HOST}:{port}"}
    try:
        with closing(HTTPConnection(web.HOST, web.DEFAULT_PORT, timeout=3)) as client:
            client.request("GET", "/", headers=headers)
            with client.getresponse() as page:
                cookie = page.getheader("Set-Cookie", "").split(";", 1)[0]
                if page.status != 200 or not cookie:
                    return False
                page.read()
            client.request("GET", "/health", headers={**headers, "Cookie": cookie})
            with client.getresponse() as response:
                if response.status != 200:
                    return False
                data = json.loads(response.read())
                return isinstance(data, dict) and data.get("status") == "ok" and data.get("database") == "ready"
    except (HTTPException, OSError, ValueError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["serve", "healthcheck"], nargs="?", default="serve")
    args = parser.parse_args()
    try:
        port = published_port(os.environ.get("AI_GROUP_PORT", str(web.DEFAULT_PORT)))
    except ValueError as error:
        parser.error(str(error))
    if args.command == "healthcheck":
        return 0 if healthy(port) else 1

    os.umask(0o077)
    folder = Path("/data/workspace")
    try:
        with web.workspace_lock(folder, owner="web") as lease:
            frontend = web._prepare(folder)
            with socket.create_server(("0.0.0.0", web.DEFAULT_PORT)) as sock:
                sock.setblocking(False)
                code = asyncio.run(web.serve(frontend, folder, sock, lease, browse=False,
                                             output=sys.stdout, published_port=port))
    except Exception as error:
        code = web.startup_exit_code(error)
    if code:
        print(web._ERRORS.get(code, "AI Group Web 启动失败。"), file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
