from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import db as dbmod
from app.config import get_settings
from app.routers import alerts, chat, feed, imports, onboarding, operations, workspaces
from app.services.ingestion import purge_expired_files


@asynccontextmanager
async def lifespan(app: FastAPI):
    with dbmod.session_factory()() as db:  # session_factory() creates the engine on first use
        purge_expired_files(db)
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="ClearView API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origins, allow_methods=["*"], allow_headers=["*"])
    for r in (workspaces, onboarding, imports, operations, feed, alerts, chat):
        app.include_router(r.router)

    @app.get("/api/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    return app


app = create_app()
