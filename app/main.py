import logging

from fastapi import Depends, FastAPI

from app.auth import require_internal_token
from app.config import get_settings
from app.routers import health, zuro


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level.upper())

    app = FastAPI(
        title="Tarklo AI Service",
        version="0.1.0",
        # Internal service: docs only in development.
        docs_url="/docs" if settings.env == "development" else None,
        redoc_url=None,
    )
    app.include_router(health.router)
    app.include_router(zuro.router, dependencies=[Depends(require_internal_token)])
    return app


app = create_app()
