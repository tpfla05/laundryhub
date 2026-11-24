from datetime import UTC, datetime
from typing import Annotated

from fastapi import HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.database import get_engine
from app.schema import user
from app.tokens import hash_token

bearer = HTTPBearer(auto_error=False)


def current_user(credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)]) -> int:
    if credentials is None:
        raise HTTPException(401, "A valid Bearer token is required.", headers={"WWW-Authenticate": "Bearer"})
    try:
        with get_engine().connect() as connection:
            user_id = connection.execute(select(user.c.user_id).where(
                user.c.token_hash == hash_token(credentials.credentials),
                user.c.token_expires_at > datetime.now(UTC).replace(tzinfo=None),
            )).scalar_one_or_none()
    except (RuntimeError, SQLAlchemyError):
        raise HTTPException(503, "Database unavailable.") from None
    if user_id is None:
        raise HTTPException(401, "A valid Bearer token is required.", headers={"WWW-Authenticate": "Bearer"})
    return user_id
