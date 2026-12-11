from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app import config
from app.db import Base, add_missing_columns, engine
from app.routers import areas, news, sites, stats


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="EnergyAds", version="0.1.0", lifespan=lifespan)

    if config.CORS_ORIGINS:
        app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["GET", "POST", "PATCH"], allow_headers=["Authorization", "Content-Type"])

    @app.get("/api/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    app.include_router(areas.router)
    app.include_router(stats.router)
    app.include_router(sites.router)
    app.include_router(news.router)

    # Serve the built map last so /api/* routes take priority.
    if config.FRONTEND_DIR.is_dir():
        app.mount("/", StaticFiles(directory=config.FRONTEND_DIR, html=True), name="frontend")
    else:

        @app.get("/", include_in_schema=False)
        def frontend_not_built():
            return {
                "message": "Frontend not built. Run `make frontend`, or use the Vite dev server "
                "(`make dev`, http://localhost:5173)."
            }
    return app


app = create_app()
