from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.api.routes_admin import router as admin_router
from backend.app.api.routes_agent import router as agent_router
from backend.app.api.routes_auth import router as auth_router
from backend.app.api.routes_documents import router as documents_router
from backend.app.api.routes_health import router as health_router
from backend.app.api.routes_tickets import router as tickets_router
from backend.app.config import settings
from backend.app.db.session import engine
from backend.app.services.agent.checkpointer import close_checkpointers


@asynccontextmanager
async def lifespan(_: FastAPI):
    Path(settings.UPLOAD_DIR).mkdir(parents=True, exist_ok=True)
    yield
    await close_checkpointers()
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title="SupportPilot AI",
        version="0.1.0",
        description="Multi-Tenant Intelligent Customer Support & Knowledge Management Platform",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(documents_router)
    app.include_router(tickets_router)
    app.include_router(agent_router)
    app.include_router(admin_router)

    return app


app = create_app()
