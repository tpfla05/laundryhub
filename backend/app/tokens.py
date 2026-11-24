from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy import Connection, insert

from app.schema import user


def hash_token(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def issue_token(connection: Connection, lifetime: timedelta) -> tuple[str, datetime]:
    token = token_urlsafe(32)
    expires_at = datetime.now(UTC).replace(microsecond=0) + lifetime
    connection.execute(insert(user).values(token_hash=hash_token(token),
        token_expires_at=expires_at.replace(tzinfo=None), created_at=datetime.now(UTC).replace(tzinfo=None)))
    return token, expires_at
