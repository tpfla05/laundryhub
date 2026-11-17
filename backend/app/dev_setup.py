"""Prepare local MySQL fixtures for the room status API."""

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe

from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.database import create_mysql_engine


DATABASE = "laundryhub_dev"
SCHEMA = Path(__file__).resolve().parents[1] / "sql" / "schema.sql"


def fixture_id(connection: Connection, select_sql: str, insert_sql: str, **values) -> int:
    existing = connection.execute(text(select_sql), values).scalar_one_or_none()
    if existing is not None:
        return existing
    return connection.execute(text(insert_sql), values).lastrowid


def seed_room(connection: Connection, now: datetime) -> int:
    school_id = fixture_id(
        connection,
        "SELECT school_id FROM school WHERE school_name = :name",
        "INSERT INTO school (school_name) VALUES (:name)",
        name="한경국립대학교",
    )
    dormitory_id = fixture_id(
        connection,
        "SELECT dormitory_id FROM dormitory WHERE school_id = :school_id AND dormitory_name = :name",
        "INSERT INTO dormitory (school_id, dormitory_name, dormitory_type) VALUES (:school_id, :name, '혼합')",
        school_id=school_id,
        name="나래관",
    )
    room_id = fixture_id(
        connection,
        "SELECT room_id FROM laundry_room WHERE dormitory_id = :dormitory_id AND room_name = :name",
        "INSERT INTO laundry_room (dormitory_id, room_name, floor) VALUES (:dormitory_id, :name, '1')",
        dormitory_id=dormitory_id,
        name="남자 세탁실",
    )
    devices = {}
    for number, (status, row, column, last_seen) in enumerate(
        [
            ("available", 1, 1, now),
            ("running", 1, 2, now),
            ("finished", 2, 1, now),
            ("offline", 2, 2, None),
        ],
        start=1,
    ):
        devices[number] = fixture_id(
            connection,
            "SELECT device_id FROM device WHERE room_id = :room_id AND machine_number = :number",
            """
            INSERT INTO device (room_id, machine_number, layout_row, layout_column, status, last_received_at)
            VALUES (:room_id, :number, :row, :column, :status, :last_seen)
            """,
            room_id=room_id,
            number=number,
            row=row,
            column=column,
            status=status,
            last_seen=last_seen,
        )

    connection.execute(
        text("""
            INSERT INTO wash_cycle (device_id, current_stage, started_at, estimated_end_at)
            SELECT :device_id, 'rinse', :started_at, :estimated_end_at
            WHERE NOT EXISTS (SELECT 1 FROM wash_cycle WHERE device_id = :device_id)
        """),
        {
            "device_id": devices[2],
            "started_at": now - timedelta(minutes=10),
            "estimated_end_at": now + timedelta(minutes=20),
        },
    )
    return room_id


def prepare() -> dict[str, int | str]:
    if get_settings().db_host not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError("Development setup requires a loopback DB_HOST.")

    # Reuse the table definitions without running schema.sql's default CREATE/USE.
    _, marker, tables = SCHEMA.read_text(encoding="utf-8").partition("\nUSE laundryhub;")
    if not marker:
        raise RuntimeError("Unable to find the start of the table definitions in schema.sql.")

    token = token_urlsafe(32)
    now = datetime.now(UTC).replace(microsecond=0)
    expires_at = now + timedelta(hours=1)
    engine = create_mysql_engine(database=None)
    try:
        with engine.connect() as connection:
            locked = connection.execute(text("SELECT GET_LOCK('laundryhub_dev_setup', 5)")).scalar_one()
            if locked != 1:
                raise RuntimeError("Another development setup is running.")
            connection.exec_driver_sql("CREATE DATABASE IF NOT EXISTS laundryhub_dev DEFAULT CHARACTER SET utf8mb4")
            connection.exec_driver_sql("USE laundryhub_dev")
            for statement in tables.strip().removesuffix("SHOW TABLES;").split(";"):
                if statement.strip():
                    connection.exec_driver_sql(statement)
            connection.commit()

            with connection.begin():
                room_id = seed_room(connection, now.replace(tzinfo=None))
                connection.execute(
                    text("INSERT INTO `user` (token_hash, token_expires_at) VALUES (:token_hash, :expires_at)"),
                    {"token_hash": sha256(token.encode("utf-8")).hexdigest(), "expires_at": expires_at.replace(tzinfo=None)},
                )
    finally:
        # Closing the MySQL session releases the setup lock.
        engine.dispose()

    return {"database": DATABASE, "roomId": room_id, "token": token, "expiresAt": expires_at.isoformat()}


def main() -> None:
    try:
        result = prepare()
    except SQLAlchemyError as exc:
        original = getattr(exc, "orig", None)
        code = original.args[0] if getattr(original, "args", ()) else "unknown"
        raise SystemExit(f"MySQL setup failed (code {code}). Check MySQL availability and permissions.") from None
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    print(json.dumps(result))


if __name__ == "__main__":
    main()
