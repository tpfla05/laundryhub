import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.database import get_engine
from app.location_auth import router as auth_router
from app.rooms import router as rooms_router
from app.iot import router as iot_router
from app.notifications import router as notifications_router, push_configured
from app.config import get_settings
from app.inference import get_bundle
from app.schema import metadata
from app.worker import run


@asynccontextmanager
async def lifespan(app):
    stop = threading.Event()
    worker = threading.Thread(target=run, args=(stop,), name="laundry-push", daemon=True)
    worker.start()
    yield
    stop.set()
    from starlette.concurrency import run_in_threadpool
    await run_in_threadpool(worker.join, 15)


app = FastAPI(title="LaundryHub API", version="0.2.0", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(rooms_router)
app.include_router(iot_router)
app.include_router(notifications_router)


@app.middleware("http")
async def private_api_responses(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(SQLAlchemyError)
async def unavailable_database(request, exc):
    logging.getLogger(__name__).error("Database operation failed: %s", type(exc).__name__)
    return JSONResponse(status_code=503, content={"detail": "Database unavailable."})


@app.exception_handler(RuntimeError)
async def unavailable_service(request, exc):
    logging.getLogger(__name__).error("Service unavailable: %s", type(exc).__name__)
    return JSONResponse(status_code=503, content={"detail": "Service configuration unavailable."})


@app.get("/health/ready", tags=["health"])
def readiness():
    settings = get_settings()
    checks = {"database": False, "schema": False, "model": False,
        "push": push_configured(), "iot": bool(settings.iot_token.get_secret_value()),
        "room": settings.narae_male_room_id is not None,
        "location": all(v is not None for v in (settings.campus_latitude, settings.campus_longitude, settings.campus_radius_m))}
    try:
        engine = get_engine()
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        checks["database"] = True
        checks["schema"] = set(metadata.tables) <= set(inspect(engine).get_table_names())
    except (RuntimeError, SQLAlchemyError):
        pass
    try:
        get_bundle()
        checks["model"] = True
    except Exception:
        pass
    ready = all(checks.values())
    return JSONResponse(status_code=200 if ready else 503,
        content={"status": "ready" if ready else "not_ready", "checks": checks})


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db", tags=["health"])
def database_health() -> dict[str, str]:
    try:
        engine = get_engine()
    except RuntimeError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Set DB_USER and DB_PASSWORD in backend/.env.",
        ) from None

    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1")).scalar_one()
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connection unavailable. Check MySQL and backend/.env.",
        ) from None

    return {"status": "ok", "database": "connected"}
