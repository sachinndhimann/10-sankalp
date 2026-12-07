from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .config import ON_VERCEL, settings
from .db import Base, engine
from . import llm, mailer, webpush
from .routers import auth, backup, days, expenses, insights, mcp, billing, oauth, progress, push, voice, export


def create_app() -> FastAPI:
    # Everything lives under /api, the one path routed to this service on Vercel, docs included.
    app = FastAPI(title="Ten Sankalps API", version="1.2.0", docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    Base.metadata.create_all(engine)

    for r in (auth.router, days.router, expenses.router, progress.router, backup.router, voice.router, insights.router, mcp.router, push.router, oauth.router, billing.router, export.router):
        app.include_router(r)

    @app.get("/api/status")
    def status():
        """What is and is not configured, as yes/no only. Safe to open in a browser after deploying."""
        try:
            with engine.connect() as c:
                c.exec_driver_sql("SELECT 1")
            db_ok = True
        except Exception:
            db_ok = False
        return {"database": db_ok, "database_kind": engine.dialect.name, "google_sign_in": bool(settings.google_client_id),
                "secret_key": settings.secret_key != "dev-only-change-me", "ai": llm.available(), "push": webpush.configured(),
                "cron_secret": bool(settings.cron_secret), "email_fallback": mailer.configured(), "oauth_for_mcp": True, "billing": settings.billing_on, "razorpay_plans": bool(settings.razorpay_plan_monthly and settings.razorpay_plan_yearly),
                "on_vercel": ON_VERCEL}

    @app.get("/api/health")
    def health():
        return {"ok": True}

    # Locally (uvicorn, Docker) the backend also serves the static frontend from the same origin.
    # On Vercel the frontend is its own "web" service and this folder isn't in the bundle, so nothing is mounted.
    if settings.frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=settings.frontend_dir, html=True), name="frontend")
    return app


app = create_app()
