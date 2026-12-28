"""Read explicitly selected API configuration without overriding the process."""
import os
from pathlib import Path


def _strip_env_value(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key.removeprefix("export ").strip()
        if key and key not in os.environ:
            os.environ[key] = _strip_env_value(value)


def load_service_env(*paths: Path) -> None:
    """First file wins. Local SQLite workspaces never use the server configuration."""
    if os.getenv("AI_GROUP_DESKTOP_DATA") or os.getenv("AI_GROUP_SKIP_ENV") == "1":
        return
    for path in paths:
        _load_env_file(path)
