import base64
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import auth, iot, location_auth, main, notifications, rooms
from app.config import Settings
from app.generate_keys import generate_keys
from app.schema import device, dormitory, initialize, room, school, user
from app.tokens import hash_token


@pytest.fixture
def service(monkeypatch, tmp_path, vapid_keys):
    admin = None
    database_name = None
    if os.environ.get("LAUNDRYHUB_TEST_MYSQL") == "1":
        from app.database import create_mysql_engine
        from sqlalchemy import text
        if Settings().db_host not in {"127.0.0.1", "localhost", "::1"}:
            pytest.fail("MySQL integration tests require a loopback DB_HOST")
        database_name = "laundryhub_test_" + uuid.uuid4().hex
        admin = create_mysql_engine(None)
        with admin.begin() as connection:
            connection.execute(text(f"CREATE DATABASE `{database_name}` DEFAULT CHARACTER SET utf8mb4"))
        engine = create_mysql_engine(database_name)
    else:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    initialize(engine)
    public_key, private_key = vapid_keys
    settings = Settings(_env_file=None, iot_token="test-sensor-secret", narae_male_room_id=1,
        campus_latitude=37.011667, campus_longitude=127.264072, campus_radius_m=300,
        model_path=tmp_path / "missing.joblib", vapid_public_key=public_key,
        vapid_private_key=private_key, vapid_subject="mailto:test@example.org")
    import app.inference as inference
    import app.worker as worker
    for module in (auth, iot, location_auth, main, notifications, rooms, inference, worker):
        if hasattr(module, "get_engine"):
            monkeypatch.setattr(module, "get_engine", lambda: engine)
        if hasattr(module, "get_settings"):
            monkeypatch.setattr(module, "get_settings", lambda: settings)
    inference.get_bundle.cache_clear()
    now = datetime.now(UTC).replace(tzinfo=None)
    with engine.begin() as connection:
        connection.execute(insert(school).values(school_id=1, school_name="test"))
        connection.execute(insert(dormitory).values(dormitory_id=1, school_id=1, dormitory_name="test", dormitory_type="mixed"))
        connection.execute(insert(room).values(room_id=1, dormitory_id=1, room_name="test", floor="1"))
        for number in (1, 2):
            connection.execute(insert(device).values(device_id=number, room_id=1, machine_number=number,
                layout_row=1, layout_column=number, status="available", last_received_at=now))
        for user_id, token in ((1, "browser-token"), (2, "other-token")):
            connection.execute(insert(user).values(user_id=user_id, token_hash=hash_token(token),
                token_expires_at=now + timedelta(hours=1), created_at=now))
    client = TestClient(main.app)
    yield client, engine, settings
    client.close()
    engine.dispose()
    if admin is not None:
        with admin.begin() as connection:
            connection.execute(text(f"DROP DATABASE `{database_name}`"))
        admin.dispose()
    inference.get_bundle.cache_clear()


@pytest.fixture(scope="session")
def vapid_keys():
    return generate_keys()


@pytest.fixture
def browser_headers():
    return {"Authorization": "Bearer browser-token"}


@pytest.fixture
def sensor_headers():
    return {"X-Token": "test-sensor-secret"}


@pytest.fixture
def push_subscription():
    key = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    encode = lambda value: base64.urlsafe_b64encode(value).decode().rstrip("=")
    return {"subscription": {"endpoint": "https://fcm.googleapis.com/fcm/send/test-endpoint",
        "keys": {"p256dh": encode(key), "auth": encode(b"0123456789abcdef")}}}
