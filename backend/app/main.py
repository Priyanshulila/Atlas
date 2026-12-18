from fastapi import FastAPI

from app.api import auth, cloud, containers, health, iac, pipeline, projects, repositories, users, webhooks
from app.core.config import get_settings
from app.core.logging import configure_logging


def create_app() -> FastAPI:
    configure_logging(get_settings().log_level)
    app = FastAPI(title="ATLAS API", version="0.7.0")
    for module in (health, auth, users, projects, repositories, pipeline, containers, iac, cloud, webhooks):
        app.include_router(module.router, prefix="/api/v1")
    return app


app = create_app()
