"""Local development API with MySQL storage."""
import os
from pathlib import Path
import sys

API = Path(__file__).resolve().parent
ENGINE = API.parents[1] / "packages/engine"
sys.path.insert(0, str(ENGINE))

from app.core.environment import load_service_env

load_service_env(API / ".env", API.parents[1] / ".env")

from app.config import settings


if __name__ == "__main__":
    import uvicorn

    os.chdir(API)
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        app_dir=str(API),
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        reload_dirs=[str(API), str(ENGINE / "app")] if settings.DEBUG else None,
    )
elif __name__ != "__mp_main__":
    # Uvicorn imports its factory in the worker. The reload parent needs no API instance.
    from app.main import create_app

    app = create_app()
