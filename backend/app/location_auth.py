from datetime import datetime, timedelta
from math import asin, cos, radians, sin, sqrt

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.database import get_engine
from app.tokens import issue_token


router = APIRouter(prefix="/api/auth", tags=["auth"])
EARTH_RADIUS_M = 6_371_008.8
MAX_ACCURACY_M = 100
TOKEN_LIFETIME = timedelta(hours=12)


class BrowserLocation(BaseModel):
    latitude: float = Field(strict=True, ge=-90, le=90)
    longitude: float = Field(strict=True, ge=-180, le=180)
    accuracy: float = Field(strict=True, ge=0, allow_inf_nan=False)


class LocationToken(BaseModel):
    token: str
    expires_at: datetime = Field(serialization_alias="expiresAt")


def distance_m(location: BrowserLocation, latitude: float, longitude: float) -> float:
    center_lat = radians(latitude)
    point_lat = radians(location.latitude)
    delta_lat = point_lat - center_lat
    delta_lon = radians(location.longitude - longitude)
    haversine = sin(delta_lat / 2) ** 2 + cos(center_lat) * cos(point_lat) * sin(delta_lon / 2) ** 2
    return 2 * EARTH_RADIUS_M * asin(min(1, sqrt(haversine)))


@router.post(
    "/location",
    response_model=LocationToken,
    responses={
        403: {"description": "Position outside the campus area or too inaccurate"},
        503: {"description": "Campus area or database unavailable"},
    },
)
def verify_location(location: BrowserLocation, response: Response) -> LocationToken:
    settings = get_settings()
    latitude, longitude, radius = settings.campus_latitude, settings.campus_longitude, settings.campus_radius_m
    if latitude is None or longitude is None or radius is None:
        raise HTTPException(503, "Campus area is not configured.")
    if location.accuracy > MAX_ACCURACY_M or distance_m(location, latitude, longitude) + location.accuracy > radius:
        raise HTTPException(403, "Position is outside the campus area or too inaccurate.")

    try:
        with get_engine().begin() as connection:
            token, expires_at = issue_token(connection, TOKEN_LIFETIME)
    except (RuntimeError, SQLAlchemyError):
        raise HTTPException(503, "Database unavailable.") from None

    response.headers["Cache-Control"] = "no-store"
    return LocationToken(token=token, expires_at=expires_at)
