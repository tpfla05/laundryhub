from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy import Connection, text


def hash_token(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def issue_token(connection: Connection, lifetime: timedelta) -> tuple[str, datetime]:
    token = token_urlsafe(32)
    expires_at = datetime.now(UTC).replace(microsecond=0) + lifetime
    connection.execute(
        text("INSERT INTO `user` (token_hash, token_expires_at) VALUES (:token_hash, :expires_at)"),
        {"token_hash": hash_token(token), "expires_at": expires_at.replace(tzinfo=None)},
    )
    return token, expires_at
