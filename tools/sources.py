"""List project sources in a checkout or an exported source archive."""
from pathlib import Path
import os
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
_TOP_LEVEL = {"apps", "assets", "docs", "packages", "quality", "tools", ".github", ".githooks"}
_OMIT = {
    "node_modules", "__pycache__", ".test-data", ".venv", ".cache", "dist", "dist-ssr",
    "build", "uploads", "static", "logs", "playwright-report", "test-results",
}


def source_files() -> list[Path]:
    if (ROOT / ".git").exists() and shutil.which("git"):
        output = subprocess.check_output(
            ["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT
        ).decode("utf-8")
        return sorted({ROOT / name for name in output.split("\0") if name and (ROOT / name).is_file()})

    files = []
    for folder, dirs, names in os.walk(ROOT, followlinks=False):
        base = Path(folder)
        dirs[:] = [
            d for d in dirs if (base != ROOT or d in _TOP_LEVEL) and d not in _OMIT
            and base / d != ROOT / "apps/desktop/release"
            and (base / d).resolve().is_relative_to(ROOT)
        ]
        for name in names:
            path = base / name
            if name.startswith(".env") and name != ".env.example":
                continue
            if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(ROOT):
                files.append(path)
    return sorted(files)
