from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import Base, engine
from .routers import auth, backup, days, expenses, progress


def create_app() -> FastAPI:
    app = FastAPI(title="Ten Sankalps API", version="1.0.0")
    Base.metadata.create_all(engine)

    for r in (auth.router, days.router, expenses.router, progress.router, backup.router):
        app.include_router(r)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    # The frontend is plain static files, served from the same origin so the session cookie just works.
    if settings.frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=settings.frontend_dir, html=True), name="frontend")
    return app


app = create_app()
