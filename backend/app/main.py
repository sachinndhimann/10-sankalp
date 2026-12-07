from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import Base, engine
from .routers import auth, backup, days, expenses, insights, mcp, progress, voice


def create_app() -> FastAPI:
    # Everything lives under /api, the one path routed to this service on Vercel, docs included.
    app = FastAPI(title="Ten Sankalps API", version="1.1.0", docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    Base.metadata.create_all(engine)

    for r in (auth.router, days.router, expenses.router, progress.router, backup.router, voice.router, insights.router, mcp.router):
        app.include_router(r)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    # Locally (uvicorn, Docker) the backend also serves the static frontend from the same origin.
    # On Vercel the frontend is its own "web" service and this folder isn't in the bundle, so nothing is mounted.
    if settings.frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=settings.frontend_dir, html=True), name="frontend")
    return app


app = create_app()
