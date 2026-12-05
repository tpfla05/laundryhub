from functools import lru_cache

from sqlalchemy import Engine, URL, create_engine

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_mysql_engine(get_settings().db_name)


def create_mysql_engine(database: str | None) -> Engine:
    settings = get_settings()
    password = settings.db_password.get_secret_value()
    if not settings.db_user or not password:
        raise RuntimeError("Set DB_USER and DB_PASSWORD in backend/.env.")

    url = URL.create(
        drivername="mysql+pymysql",
        username=settings.db_user,
        password=password,
        host=settings.db_host,
        port=settings.db_port,
        database=database,
        query={"charset": "utf8mb4"},
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5, "read_timeout": 5, "write_timeout": 5},
    )
