import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from app.auth import require_internal_token
from app.config import get_settings
from app.providers import validate_providers
from app.routers import agents, health, pilo, practice, zuro


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Outside development a missing key or bad model spec stops the service here.
    validate_providers()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level.upper())

    app = FastAPI(
        title="Tarklo AI Service",
        version="0.1.0",
        # Internal service: docs only in development.
        docs_url="/docs" if settings.is_development else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    internal = [Depends(require_internal_token)]
    app.include_router(health.router)
    app.include_router(zuro.router, dependencies=internal)
    app.include_router(zuro.live_router)
    app.include_router(pilo.router, dependencies=internal)
    app.include_router(agents.router, dependencies=internal)
    app.include_router(practice.router, dependencies=internal)
    return app


app = create_app()
