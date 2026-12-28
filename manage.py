"""Run AI Group from a checkout. Paths never depend on the caller's cwd."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
APPS = ROOT / "apps"
ENGINE = ROOT / "packages/engine"
WORKSPACE = ROOT / "packages/workspace"
DESKTOP = APPS / "desktop"
VENV = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PYTHON = str(VENV if VENV.is_file() else Path(sys.executable))
BUILD_PYTHON = os.getenv("DESKTOP_PYTHON") or PYTHON


def run(command: list[str | Path], cwd: Path = ROOT, **overrides: str) -> None:
    environment = {**os.environ, "PYTHONUTF8": "1", **overrides}
    result = subprocess.run([str(item) for item in command], cwd=cwd, env=environment)
    if result.returncode:
        raise SystemExit(result.returncode)


def npm(folder: Path, script: str, *args: str) -> None:
    executable = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not executable:
        raise SystemExit("请先安装 Node.js 和 npm。")
    if not (folder / "node_modules").is_dir():
        raise SystemExit(f"请先运行 npm --prefix {folder.relative_to(ROOT)} ci")
    run([executable, "run", script, *(["--", *args] if args else [])], folder,
        DESKTOP_PYTHON=BUILD_PYTHON if script.startswith("build") else PYTHON,
        E2E_PYTHON=PYTHON, VITE_API_BASE_URL="")


def prepare_workspace() -> None:
    entry = WORKSPACE / "dist/index.html"
    sources = [WORKSPACE / file for file in ("index.html", "package.json", "vite.config.ts", "package-lock.json")]
    sys.path.insert(0, str(ENGINE))
    from app.core.assets import workspace_available

    if workspace_available(WORKSPACE / "dist"):
        for directory in ("src", "public"):
            sources.extend((WORKSPACE / directory).rglob("*"))
        built = entry.stat().st_mtime_ns
        if not any(p.stat().st_mtime_ns > built for p in sources):
            return
    npm(WORKSPACE, "build")


def launch_web(args: list[str]) -> None:
    if not {"--stop", "--help", "-h"}.intersection(args):
        prepare_workspace()
    run([PYTHON, APPS / "web/main.py", *args])


def build(product: str) -> None:
    if product == "workspace":
        npm(WORKSPACE, "build")
        return
    if os.name != "nt":
        raise SystemExit("Windows 安装包需要在 Windows 构建。源码运行可用 python manage.py web。")
    run([PYTHON, ROOT / "tools/check_structure.py"])
    if product in ("desktop", "all"):
        npm(DESKTOP, "build")
    else:
        npm(WORKSPACE, "build")
    if product in ("web", "all"):
        # The Web archive needs neither Electron nor its node_modules. The
        # desktop build already produced the UI when building both products.
        run(["node", ROOT / "tools/release/bundle-runtime.cjs", "--web"], DESKTOP_PYTHON=BUILD_PYTHON)
    verify(product)


def verify(scope: str) -> None:
    run([PYTHON, ROOT / "tools/release/verify.py", scope])
    if scope in ("desktop", "all"):
        run([PYTHON, DESKTOP / "tests/package-privacy.py"])


def test(scope: str) -> None:
    if scope in ("tools", "all"):
        run([PYTHON, "-m", "unittest", "discover", "-s", "tools/tests", "-v"])
    if scope in ("engine", "all"):
        run([PYTHON, ENGINE / "tests/run_offline.py"], ENGINE)
    for app in ("api", "web"):
        if scope in (app, "all"):
            run([PYTHON, "-m", "unittest", "discover", "-s", f"apps/{app}/tests", "-p", "test_*.py", "-v"],
                AI_GROUP_SKIP_ENV="1")
    if scope in ("desktop", "all"):
        npm(DESKTOP, "test")
    if scope in ("workspace", "all"):
        npm(WORKSPACE, "test:types")
        npm(WORKSPACE, "test:e2e")


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Group 工作区")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("web", help="运行独立 Web 版，支持 --no-browser、--port、--data-dir 和 --stop", add_help=False)
    commands.add_parser("desktop", help="从源码启动桌面应用")
    commands.add_parser("api", help="启动使用 MySQL 的独立 API")
    commands.add_parser("dev", help="启动工作区的 Vite 开发服务器")
    commands.add_parser("check", help="检查项目结构、导入关系和文档链接")
    commands.add_parser("privacy", help="检查 Git 暂存区中的完整版本，不显示敏感值")
    commands.add_parser("source", help="从核对过的 Git 暂存区导出无历史源码包")
    verify_command = commands.add_parser("verify", help="核对安装包、Web 压缩包和共享界面")
    verify_command.add_argument("scope", choices=("desktop", "web", "all"), nargs="?", default="all")
    for name, label in (("build", "构建发布文件"), ("test", "运行离线测试")):
        task = commands.add_parser(name, help=label)
        products = ["desktop", "web", "workspace", "all"]
        if name == "test":
            products.extend(["engine", "api", "tools"])
        task.add_argument("scope", choices=products, nargs="?", default="all")
    options, extra = parser.parse_known_args()
    if options.command == "web":
        return launch_web(extra)
    if extra:
        parser.error("无法识别的参数 " + " ".join(extra))
    if options.command == "api":
        run([PYTHON, APPS / "api/main.py"], APPS / "api")
    elif options.command == "desktop":
        prepare_workspace()
        npm(DESKTOP, "dev")
    elif options.command == "dev":
        npm(WORKSPACE, "dev")
    elif options.command == "build":
        build(options.scope)
    elif options.command == "verify":
        verify(options.scope)
    elif options.command == "test":
        test(options.scope)
    elif options.command == "check":
        run([PYTHON, ROOT / "tools/check_structure.py"])
    elif options.command in ("privacy", "source"):
        run([PYTHON, ROOT / "tools/privacy.py", *(["--source"] if options.command == "source" else [])])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
