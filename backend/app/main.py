from fastapi import FastAPI, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.database import get_engine
from app.location_auth import router as auth_router
from app.rooms import router as rooms_router


app = FastAPI(title="LaundryHub API", version="0.1.0")
app.include_router(auth_router)
app.include_router(rooms_router)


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
