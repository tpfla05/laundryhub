import struct
import zlib
from datetime import UTC, datetime, timedelta

import numpy as np
from sqlalchemy import func, insert, select, update

from app import iot
from app.inference import FEATURES
from app.schema import block, cycle, delivery, device, receipt, request, runtime, subscription, user
from app.worker import tick


def observation(client, headers, event, when, event_id=None, boot="BOOT-A", features=None):
    body = dict(device="washer-1", bootId=boot, eventId=event_id or str(when),
        measuredAt=when.isoformat(), event=event, features=features)
    return client.post("/api/iot/observations", headers=headers, json=body)


def test_location_auth_and_expired_tokens(service, browser_headers):
    client, engine, settings = service
    assert client.get("/api/rooms/narae-male").status_code == 401
    assert client.post("/api/auth/location", json=dict(latitude=0., longitude=0., accuracy=1.)).status_code == 403
    result = client.post("/api/auth/location", json=dict(latitude=settings.campus_latitude,
        longitude=settings.campus_longitude, accuracy=10.))
    assert result.status_code == 200
    token = result.json()["token"]
    response = client.get("/api/rooms/narae-male", headers={"Authorization": "Bearer " + token})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    with engine.begin() as connection:
        connection.execute(update(user).values(token_expires_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)))
    assert client.get("/api/rooms/narae-male", headers=browser_headers).status_code == 401


def test_completion_dedup_cancellation_and_delivery(service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    now = datetime.now(UTC) - timedelta(minutes=1)
    assert observation(client, {}, "start", now).status_code == 401
    assert observation(client, sensor_headers, "start", now).json()["status"] == "accepted"
    assert observation(client, sensor_headers, "start", now).json()["status"] == "duplicate"
    for _ in range(2):
        assert client.post("/api/push/subscriptions", headers=browser_headers, json=push_subscription).status_code == 200
    body = {"machineId": "washer-01", "cycleId": 1}
    assert client.post("/api/notifications/requests", headers=browser_headers,
        json={**body, "cycleId": 999}).status_code == 409
    first = client.post("/api/notifications/requests", headers=browser_headers, json=body)
    assert first.status_code == 200
    assert first.json() == client.post("/api/notifications/requests", headers=browser_headers, json=body).json()
    assert len(client.get("/api/notifications/requests", headers=browser_headers).json()["requests"]) == 1
    assert observation(client, sensor_headers, "end", now + timedelta(seconds=20)).status_code == 200
    # Retried terminal packets cannot enqueue another notification or cycle.
    observation(client, sensor_headers, "end", now + timedelta(seconds=20))
    sent = []
    tick(engine, lambda sub, payload: sent.append(payload))
    tick(engine, lambda sub, payload: sent.append(payload))
    assert len(sent) == 1 and sent[0]["cycleId"] == 1
    assert client.get("/api/rooms/narae-male", headers=browser_headers).json()["machines"][0]["status"] == "finished"
    assert client.get("/api/notifications/requests", headers=browser_headers).json()["requests"] == []
    with engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(subscription)).scalar_one() == 1
        assert connection.execute(select(func.count()).select_from(cycle)).scalar_one() == 1
        assert connection.execute(select(request.c.notification_status)).scalar_one() == "sent"


def test_cancel_is_private_and_prevents_delivery(service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    now = datetime.now(UTC) - timedelta(seconds=30)
    observation(client, sensor_headers, "start", now)
    client.post("/api/push/subscriptions", headers=browser_headers, json=push_subscription)
    client.post("/api/notifications/requests", headers=browser_headers, json={"machineId": "washer-01"})
    other = {"Authorization": "Bearer other-token"}
    assert client.delete("/api/notifications/requests?machineId=washer-01", headers=other).json()["cancelled"] == 0
    assert client.delete("/api/notifications/requests?machineId=washer-01", headers=browser_headers).json()["cancelled"] == 1
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    sent = []
    tick(engine, lambda sub, payload: sent.append(payload))
    assert sent == []


def test_retry_and_permanent_expiry(service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    now = datetime.now(UTC) - timedelta(minutes=1)
    observation(client, sensor_headers, "start", now)
    client.post("/api/push/subscriptions", headers=browser_headers, json=push_subscription)
    client.post("/api/notifications/requests", headers=browser_headers, json={"machineId": "washer-01"})
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    def unavailable(sub, payload):
        raise TimeoutError()
    tick(engine, unavailable)
    with engine.begin() as connection:
        assert connection.execute(select(delivery.c.status)).scalar_one() == "pending"
        connection.execute(update(delivery).values(next_attempt_at=now.replace(tzinfo=None)))
    class Expired(Exception):
        response = type("Response", (), {"status_code": 410})()
    def expired(sub, payload):
        raise Expired()
    tick(engine, expired)
    with engine.connect() as connection:
        assert connection.execute(select(delivery.c.status)).scalar_one() == "failed"
        assert connection.execute(select(request.c.notification_status)).scalar_one() == "failed"


def test_stale_data_offline_and_reboot(service, browser_headers, sensor_headers):
    client, engine, _ = service
    now = datetime.now(UTC) - timedelta(seconds=40)
    observation(client, sensor_headers, "start", now)
    observation(client, sensor_headers, "spin", now + timedelta(seconds=10))
    assert observation(client, sensor_headers, "end", now - timedelta(seconds=1), event_id="late").json()["status"] == "stale"
    with engine.connect() as connection:
        assert connection.execute(select(cycle.c.current_stage)).scalar_one() == "spin"
    client.post("/api/iot/heartbeat", headers=sensor_headers, json={"device": "washer-1", "sensor_ok": False})
    machine = client.get("/api/rooms/narae-male", headers=browser_headers).json()["machines"][0]
    assert machine["status"] == "offline" and machine["phase"] is None and machine["remainingSeconds"] is None
    client.post("/api/iot/heartbeat", headers=sensor_headers, json={"device": "washer-1", "sensor_ok": True})
    observation(client, sensor_headers, "start", now + timedelta(seconds=20), boot="BOOT-B")
    with engine.connect() as connection:
        rows = connection.execute(select(cycle).order_by(cycle.c.cycle_id)).mappings().all()
        assert rows[0]["current_stage"] == "interrupted" and rows[0]["ended_at"] is not None
        assert rows[1]["current_stage"] == "wash"
    with engine.begin() as connection:
        connection.execute(update(device).where(device.c.device_id == 1).values(
            last_received_at=(now - timedelta(minutes=5)).replace(tzinfo=None)))
    assert client.get("/api/rooms/narae-male", headers=browser_headers).json()["machines"][0]["status"] == "offline"


def test_sequence_requires_consecutive_next_phase(service, sensor_headers, monkeypatch):
    client, engine, _ = service
    bundle = {"window_seconds": 60, "confirmations": 2, "threshold": .5, "remaining_seconds": {"wash": 600, "rinse": 300}}
    monkeypatch.setattr(iot, "get_bundle", lambda: bundle)
    predicted = ["spin", "rinse", "rinse", "rinse", "rinse"]
    monkeypatch.setattr(iot, "predict", lambda features: (predicted.pop(0), .9))
    now = datetime.now(UTC) - timedelta(minutes=10)
    observation(client, sensor_headers, "start", now)
    features = dict.fromkeys(FEATURES, .1)
    for seconds in (60, 120, 240, 360, 420):
        assert observation(client, sensor_headers, None, now + timedelta(seconds=seconds), features=features).status_code == 200
    with engine.connect() as connection:
        assert connection.execute(select(cycle.c.current_stage)).scalar_one() == "rinse"
        assert connection.execute(select(cycle.c.estimated_end_at)).scalar_one() is not None


def raw_packet(events=(), blocks=(), now_ms=120000, boot=123):
    body = struct.pack("<4sIIHH", b"LHR1", boot, now_ms, len(blocks), len(events))
    body += b"".join(struct.pack("<BBHII", *event) for event in events)
    return body + b"".join(blocks)


def raw_record(seq, t0, corrupt=False):
    values = np.tile(np.array([[1, 2, 3], [3, 5, 8]], dtype="<i2"), (100, 1)).tobytes()
    rec = struct.pack("<HBBIIIHHI", 0x484C, 1, 0, seq, t0, t0 + 1000, 200, 0, 0) + values
    crc = zlib.crc32(rec)
    return rec[:20] + struct.pack("<I", crc + 1 if corrupt else crc) + rec[24:]


def test_raw_crc_and_durable_dedup(service, sensor_headers):
    client, engine, settings = service
    settings.model_path.write_bytes(b"invalid-model-file")
    headers = {**sensor_headers, "X-Device": "washer-1"}
    packet = raw_packet(events=[(1, 1, 0, 1, 1000), (3, 1, 0, 61, 61000)],
        blocks=[raw_record(1, 1000), raw_record(2, 2000, corrupt=True)])
    first = client.post("/api/iot/raw", headers=headers, content=packet)
    assert first.status_code == 200, first.text
    assert first.json()["newBlocks"] == 1 and first.json()["badBlocks"] == 1
    assert client.post("/api/iot/raw", headers=headers, content=packet).json()["newBlocks"] == 0
    with engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(block)).scalar_one() == 1
        assert connection.execute(select(func.count()).select_from(cycle)).scalar_one() == 1
        assert connection.execute(select(cycle.c.current_stage)).scalar_one() == "end"
    assert client.post("/api/iot/raw", headers=headers, content=b"bad").status_code == 422


def test_raw_runs_real_model(service, sensor_headers):
    import joblib
    import pandas as pd
    import sklearn
    from sklearn.ensemble import RandomForestClassifier
    from app.inference import get_bundle

    client, engine, settings = service
    model = RandomForestClassifier(n_estimators=3, random_state=0).fit(
        pd.DataFrame(np.random.default_rng(0).random((20, len(FEATURES))), columns=FEATURES),
        ["wash", "rinse", "spin", "end"] * 5)
    joblib.dump(dict(format=1, model=model, features=FEATURES, sklearn_version=sklearn.__version__,
        window_seconds=60, sample_rate_hz=200, confirmations=2, threshold=.5, remaining_seconds={"wash": 1200}), settings.model_path)
    get_bundle.cache_clear()
    headers = {**sensor_headers, "X-Device": "washer-1"}
    packet = raw_packet(events=[(1, 1, 0, 1, 0)],
        blocks=[raw_record(index + 1, index * 1000) for index in range(60)], now_ms=61000)
    response = client.post("/api/iot/raw", headers=headers, content=packet)
    assert response.status_code == 200, response.text
    assert response.json()["model"] == "ready"
    with engine.connect() as connection:
        assert connection.execute(select(runtime.c.last_prediction_at)).scalar_one() is not None
        assert connection.execute(select(func.count()).select_from(receipt)).scalar_one() == 2


def test_push_endpoint_and_feature_validation(service, browser_headers, sensor_headers, push_subscription):
    client, _, _ = service
    push_subscription["subscription"]["endpoint"] = "https://127.0.0.1/internal"
    assert client.post("/api/push/subscriptions", headers=browser_headers, json=push_subscription).status_code == 422
    now = datetime.now(UTC)
    assert observation(client, sensor_headers, None, now, features={"x_std": 1}).status_code == 422
    assert observation(client, sensor_headers, "start", now.replace(tzinfo=None)).status_code == 422
    assert observation(client, sensor_headers, "start", now + timedelta(hours=1)).status_code == 422
    ready = client.get("/health/ready")
    assert ready.status_code == 503 and ready.json()["checks"]["model"] is False
