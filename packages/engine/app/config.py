"""Process settings, independent of the launcher and its working directory."""
import os
from pathlib import Path
from urllib.parse import quote

from app import __version__


def _env_str(name: str, default: str) -> str:
    return os.getenv(name, default)


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    """应用配置"""
    APP_NAME: str = _env_str("APP_NAME", "AI Group")
    APP_VERSION: str = _env_str("APP_VERSION", __version__)
    DEBUG: bool = _env_bool("DEBUG", True)
    HOST: str = _env_str("HOST", "127.0.0.1")
    PORT: int = _env_int("PORT", 8000)

    # MySQL 数据库
    DB_HOST: str = _env_str("DB_HOST", "localhost")
    DB_PORT: int = _env_int("DB_PORT", 3306)
    DB_USER: str = _env_str("DB_USER", "root")
    DB_PASSWORD: str = _env_str("DB_PASSWORD", "")
    DB_NAME: str = _env_str("DB_NAME", "ai_group")
    DB_POOL_SIZE: int = _env_int("DB_POOL_SIZE", 10)
    DB_MAX_OVERFLOW: int = _env_int("DB_MAX_OVERFLOW", 20)

    @property
    def DATABASE_URL(self) -> str:
        if os.getenv("AI_GROUP_DESKTOP_DATA"):
            folder = Path(os.environ["AI_GROUP_DESKTOP_DATA"]).resolve()
            folder.mkdir(parents=True, exist_ok=True)
            return "sqlite+aiosqlite:///" + (folder / "workspace.db").as_posix()
        return self._mysql_url("aiomysql")

    @property
    def DATABASE_URL_SYNC(self) -> str:
        if os.getenv("AI_GROUP_DESKTOP_DATA"):
            return "sqlite:///" + (Path(os.environ["AI_GROUP_DESKTOP_DATA"]).resolve() / "workspace.db").as_posix()
        return self._mysql_url("pymysql")

    def _mysql_url(self, driver: str) -> str:
        user = quote(self.DB_USER, safe="")
        password = quote(self.DB_PASSWORD, safe="")
        return f"mysql+{driver}://{user}:{password}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}?charset=utf8mb4"


settings = Settings()
