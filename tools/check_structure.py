"""Check repository-local references without importing apps or opening databases.

Run from any working directory with Python 3.10+. No third-party dependencies.
"""
import ast
import json
import re
from urllib.parse import unquote, urlsplit

if __package__:
    from .sources import ROOT, source_files
else:
    from sources import ROOT, source_files


def python_module_exists(module: str) -> bool:
    path = ROOT / "packages/engine" / module.replace(".", "/")
    return path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()


def check() -> list[str]:
    errors = []
    files = source_files()
    for file in files:
        label = file.relative_to(ROOT).as_posix()
        if file.suffix == ".md":
            # Ignore code samples; validate only local file/directory link targets.
            text = re.sub(r"^```.*?^```[^\n]*", "", file.read_text(encoding="utf-8"), flags=re.M | re.S)
            for match in re.finditer(r"\]\(([^\s)]+)\)", text):
                target = urlsplit(match.group(1))
                if target.scheme or target.netloc or not target.path or target.path.startswith("/"):
                    continue
                path = file.parent / unquote(target.path)
                if not path.exists():
                    errors.append(f"{label}: missing link target {match.group(1)}")
        if file.suffix == ".py":
            try:
                tree = ast.parse(file.read_text(encoding="utf-8-sig"), filename=label)
            except SyntaxError as error:
                errors.append(f"{label}:{error.lineno}: {error.msg}")
                continue
            for node in ast.walk(tree):
                modules = ([node.module] if isinstance(node, ast.ImportFrom) and not node.level
                           else [alias.name for alias in node.names] if isinstance(node, ast.Import) else [])
                for module in modules:
                    if module and (module == "app" or module.startswith("app.")) and not python_module_exists(module):
                        errors.append(f"{label}:{node.lineno}: missing Python module {module}")

    for name in (
        "manage.py", "apps/api/main.py", "apps/desktop/service.py", "apps/web/main.py",
        "packages/engine/app/main.py", "packages/workspace/src/App.vue",
        "quality/workflows/web-workspace.cjs", "quality/workflows/shared-window.cjs",
        "tools/release/bundle-desktop.cjs", "tools/release/bundle-runtime.cjs",
        "tools/release/build-installer.ps1", "tools/release/package-web.py", "tools/release/verify.py",
    ):
        if not (ROOT / name).is_file():
            errors.append(f"Missing entry point: {name}")

    version = None
    for folder in ("apps/desktop", "packages/workspace"):
        directory = ROOT / folder
        package = json.loads((directory / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((directory / "package-lock.json").read_text(encoding="utf-8"))
        for key in ("name", "version"):
            if not package.get(key) or any(package[key] != part.get(key) for part in (lock, lock["packages"][""])):
                errors.append(f"{folder}: package {key} differs from lockfile")
        if folder == "apps/desktop":
            version = package["version"]
            for relative in (package["main"], "src/preload.cjs", "src/runtime.cjs", "src/ui/boot.html"):
                if not (directory / relative).is_file():
                    errors.append(f"{folder}: missing application source {relative}")
            for script in package["scripts"].values():
                for tool in re.findall(r"\.\./\.\./tools/[\w./-]+", script):
                    if not (directory / tool).is_file():
                        errors.append(f"{folder}: missing release tool {tool}")
        elif package["version"] != version:
            errors.append("Workspace and desktop release versions differ")

    module = ast.parse((ROOT / "packages/engine/app/__init__.py").read_text(encoding="utf-8"))
    engine_version = next((node.value.value for node in module.body if isinstance(node, ast.Assign)
                           and isinstance(node.value, ast.Constant)
                           and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets)), None)
    if engine_version != version:
        errors.append("Engine and desktop release versions differ")
    return errors


if __name__ == "__main__":
    problems = check()
    for problem in problems:
        print(problem)
    if problems:
        raise SystemExit(1)
    print("PASS: local Markdown links, Python imports, application entry points, release scripts and versions")
