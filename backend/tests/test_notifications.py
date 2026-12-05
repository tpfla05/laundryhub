from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import insert, select, update

from app import test_push
from app import notifications, worker
from app.generate_keys import generate_keys
from app.schema import delivery, request, subscription, user
from app.tokens import hash_token
from app.worker import enqueue, tick
from test_pipeline import observation


OTHER = {"Authorization": "Bearer other-token"}


def start_request(service, browser_headers, sensor_headers, push_subscription):
    client, _, _ = service
    now = datetime.now(UTC) - timedelta(seconds=30)
    assert observation(client, sensor_headers, "start", now).status_code == 200
    registered = client.post("/api/push/subscriptions", headers=browser_headers, json=push_subscription)
    assert registered.status_code == 200
    result = client.post("/api/notifications/requests", headers=browser_headers, json={"machineId": "washer-01"})
    assert result.status_code == 200
    return now, registered.json()["subscriptionId"], result.json()["requestId"]


def renew(client, push_subscription):
    response = client.post("/api/push/subscriptions", headers=OTHER, json=push_subscription)
    assert response.status_code == 200, response.text
    return response.json()["subscriptionId"]


def requests(client, headers):
    response = client.get("/api/notifications/requests", headers=headers)
    assert response.status_code == 200
    return response.json()["requests"]


@pytest.mark.parametrize("invalid", ["public", "private", "mismatched", "subject"])
def test_invalid_vapid_configuration_disables_push(service, browser_headers, push_subscription, invalid):
    client, _, settings = service
    assert client.get("/api/push/config", headers=browser_headers).json() == {
        "publicKey": settings.vapid_public_key}
    if invalid == "public":
        settings.vapid_public_key = "invalid-public-key"
    elif invalid == "private":
        settings.vapid_private_key = SecretStr("invalid-private-key")
    elif invalid == "mismatched":
        settings.vapid_public_key, _ = generate_keys()
    else:
        settings.vapid_subject = "mailto:invalid"
    assert client.get("/health/ready").json()["checks"]["push"] is False
    assert client.get("/api/push/config", headers=browser_headers).status_code == 503
    assert client.post("/api/push/subscriptions", headers=browser_headers, json=push_subscription).status_code == 503


@pytest.mark.parametrize("attempts_used", [1, 2])
def test_expired_delivery_lease_respects_attempt_limit(service, browser_headers, sensor_headers,
        push_subscription, attempts_used):
    client, engine, settings = service
    settings.notification_max_attempts = 2
    now, _, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    assert observation(client, sensor_headers, "end", now + timedelta(seconds=10)).status_code == 200
    enqueue(engine)
    with engine.begin() as connection:
        connection.execute(update(delivery).values(status="sending", attempts=attempts_used,
            next_attempt_at=now.replace(tzinfo=None)))

    sent = []
    tick(engine, lambda *args: sent.append(args))
    tick(engine, lambda *args: sent.append(args))
    recovered = attempts_used == 1
    assert len(sent) == int(recovered)
    expected = "sent" if recovered else "failed"
    with engine.connect() as connection:
        assert connection.execute(select(delivery.c.status, delivery.c.attempts)).one() == (expected, 2)
        assert connection.execute(select(request.c.notification_status)).scalar_one() == expected


def test_renewed_request_can_be_listed_and_cancelled(service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    _, sub_id, request_id = start_request(service, browser_headers, sensor_headers, push_subscription)
    # A fresh location token remains usable even after the original one expires.
    with engine.begin() as connection:
        connection.execute(update(user).where(user.c.user_id == 1).values(
            token_expires_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)))
    assert renew(client, push_subscription) == sub_id
    assert requests(client, OTHER) == [{"requestId": request_id, "cycleId": 1, "machineId": "washer-01"}]
    sent = []
    tick(engine, lambda *args: sent.append(args))
    assert sent == []  # Renewal can create delivery rows while the machine is still running.
    assert client.get("/api/notifications/requests", headers=browser_headers).status_code == 401
    assert client.delete("/api/notifications/requests?machineId=washer-01", headers=OTHER).json()["cancelled"] == 1
    assert requests(client, OTHER) == []


def test_renewed_request_delivers_after_completion(service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    now, _, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    renew(client, push_subscription)
    assert requests(client, browser_headers) == []
    assert client.delete("/api/notifications/requests?machineId=washer-01", headers=browser_headers).json()["cancelled"] == 0
    assert observation(client, sensor_headers, "end", now + timedelta(seconds=10)).status_code == 200
    sent = []
    tick(engine, lambda sub, payload: sent.append((sub["user_id"], payload)))
    tick(engine, lambda sub, payload: sent.append((sub["user_id"], payload)))
    assert len(sent) == 1 and sent[0][0] == 2 and sent[0][1]["cycleId"] == 1


@pytest.mark.parametrize("renewed", [False, True])
def test_initial_delivery_is_due_even_when_mysql_rounds_fractional_seconds(
        service, browser_headers, sensor_headers, push_subscription, monkeypatch, renewed):
    client, engine, _ = service
    now, _, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    fixed = datetime.now(UTC).replace(tzinfo=None, microsecond=900000)
    monkeypatch.setattr(worker, "utc_now", lambda: fixed)
    monkeypatch.setattr(notifications, "utc_now", lambda: fixed)
    if renewed:
        renew(client, push_subscription)
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    sent = []
    tick(engine, lambda *args: sent.append(args))
    assert len(sent) == 1


@pytest.mark.parametrize("retry", [False, True])
def test_renewal_preserves_queued_and_retry_records(service, browser_headers, sensor_headers, push_subscription, retry):
    client, engine, _ = service
    now, sub_id, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    enqueue(engine)
    if retry:
        def unavailable(*args):
            raise TimeoutError()
        tick(engine, unavailable)
    with engine.connect() as connection:
        before = dict(connection.execute(select(delivery)).mappings().one())
    assert renew(client, push_subscription) == sub_id
    with engine.begin() as connection:
        after = dict(connection.execute(select(delivery)).mappings().one())
        assert after == before
        connection.execute(update(delivery).values(next_attempt_at=now.replace(tzinfo=None)))
    sent = []
    tick(engine, lambda *args: sent.append(args))
    tick(engine, lambda *args: sent.append(args))
    assert len(sent) == 1


def test_renewal_during_send_preserves_lease_and_success(service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    now, _, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    sent = []
    def sender(sub, payload):
        with engine.connect() as connection:
            before = dict(connection.execute(select(delivery)).mappings().one())
        assert before["status"] == "sending" and before["attempts"] == 1
        renew(client, push_subscription)
        with engine.connect() as connection:
            assert dict(connection.execute(select(delivery)).mappings().one()) == before
        sent.append(payload)
    tick(engine, sender)
    tick(engine, sender)
    with engine.connect() as connection:
        assert connection.execute(select(delivery.c.status)).scalar_one() == "sent"
        assert connection.execute(select(request.c.notification_status)).scalar_one() == "sent"
    assert len(sent) == 1


def test_renewal_splits_only_the_moving_browser_and_merges_existing_cycle(
        service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    now, moving_id, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    second = deepcopy(push_subscription)
    second["subscription"]["endpoint"] += "-second"
    second_id = client.post("/api/push/subscriptions", headers=browser_headers, json=second).json()["subscriptionId"]
    third = deepcopy(push_subscription)
    third["subscription"]["endpoint"] += "-third"
    third_id = client.post("/api/push/subscriptions", headers=OTHER, json=third).json()["subscriptionId"]
    target = client.post("/api/notifications/requests", headers=OTHER, json={"machineId": "washer-01"}).json()
    renew(client, push_subscription)
    assert len(requests(client, browser_headers)) == 1
    assert requests(client, OTHER) == [{"requestId": target["requestId"], "cycleId": 1, "machineId": "washer-01"}]
    assert client.post("/api/notifications/requests", headers=OTHER,
        json={"machineId": "washer-01"}).json()["requestId"] == target["requestId"]
    # Re-registering the same endpoint does not add another delivery.
    renew(client, push_subscription)
    with engine.connect() as connection:
        rows = connection.execute(select(delivery)).mappings().all()
        assert len(rows) == 3
        assert {row["subscription_id"] for row in rows} == {moving_id, second_id, third_id}
    assert client.delete("/api/notifications/requests?machineId=washer-01", headers=OTHER).json()["cancelled"] == 1
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    sent = []
    tick(engine, lambda sub, payload: sent.append(sub["subscription_id"]))
    assert sent == [second_id]


def test_split_request_does_not_subscribe_unrelated_new_owner_browsers(
        service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    now, moving_id, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    for headers, suffix in ((browser_headers, "-old-other"), (OTHER, "-new-other")):
        sub = deepcopy(push_subscription)
        sub["subscription"]["endpoint"] += suffix
        assert client.post("/api/push/subscriptions", headers=headers, json=sub).status_code == 200
    renew(client, push_subscription)
    assert len(requests(client, OTHER)) == 1
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    sent = []
    tick(engine, lambda sub, payload: sent.append(sub["subscription_id"]))
    assert len(sent) == 2 and moving_id in sent  # Only the moving and original remaining endpoint.
    with engine.connect() as connection:
        unrelated = connection.execute(select(subscription.c.subscription_id).where(
            subscription.c.push_endpoint.endswith("-new-other"))).scalar_one()
    assert unrelated not in sent


def test_success_for_one_browser_is_preserved_while_other_browser_retries(
        service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    now, moving_id, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    other_sub = deepcopy(push_subscription)
    other_sub["subscription"]["endpoint"] += "-retry"
    client.post("/api/push/subscriptions", headers=browser_headers, json=other_sub)
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    sent = []
    def sender(sub, payload):
        if sub["subscription_id"] != moving_id:
            raise TimeoutError()
        sent.append(sub["subscription_id"])
    tick(engine, sender)
    with engine.connect() as connection:
        before = dict(connection.execute(select(delivery).where(
            delivery.c.subscription_id == moving_id)).mappings().one())
    renew(client, push_subscription)
    with engine.connect() as connection:
        after = dict(connection.execute(select(delivery).where(
            delivery.c.subscription_id == moving_id)).mappings().one())
        assert {key: value for key, value in after.items() if key != "request_id"} == {
            key: value for key, value in before.items() if key != "request_id"}
    tick(engine, sender)
    assert sent == [moving_id]


@pytest.mark.parametrize("cancelled", [False, True])
def test_cancelled_or_finalized_requests_are_not_revived(service, browser_headers, sensor_headers, push_subscription, cancelled):
    client, engine, _ = service
    now, _, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    if cancelled:
        assert client.delete("/api/notifications/requests?machineId=washer-01", headers=browser_headers).status_code == 200
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    sent = []
    tick(engine, lambda *args: sent.append(args))
    renew(client, push_subscription)
    tick(engine, lambda *args: sent.append(args))
    assert len(sent) == (0 if cancelled else 1) and requests(client, OTHER) == []


def test_inflight_delivery_can_move_into_an_existing_request(service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    now, moving_id, source_id = start_request(service, browser_headers, sensor_headers, push_subscription)
    target_sub = deepcopy(push_subscription)
    target_sub["subscription"]["endpoint"] += "-target"
    client.post("/api/push/subscriptions", headers=OTHER, json=target_sub)
    target_id = client.post("/api/notifications/requests", headers=OTHER,
        json={"machineId": "washer-01"}).json()["requestId"]
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    sent = []
    def sender(sub, payload):
        if sub["subscription_id"] == moving_id:
            with engine.connect() as connection:
                before = dict(connection.execute(select(delivery).where(
                    delivery.c.subscription_id == moving_id)).mappings().one())
            assert before["request_id"] == source_id and before["status"] == "sending"
            renew(client, push_subscription)
            with engine.connect() as connection:
                after = dict(connection.execute(select(delivery).where(
                    delivery.c.subscription_id == moving_id)).mappings().one())
            assert after == {**before, "request_id": target_id}
        sent.append(sub["subscription_id"])
    tick(engine, sender)
    tick(engine, sender)
    assert len(sent) == 2 and sent.count(moving_id) == 1
    with engine.connect() as connection:
        assert connection.execute(select(request.c.notification_status).where(
            request.c.request_id == source_id)).scalar_one() == "cancelled"
        assert connection.execute(select(request.c.notification_status).where(
            request.c.request_id == target_id)).scalar_one() == "sent"


def test_new_browser_can_join_a_live_inherited_request(service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    now, _, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    renew(client, push_subscription)
    extra = deepcopy(push_subscription)
    extra["subscription"]["endpoint"] += "-added-later"
    assert client.post("/api/push/subscriptions", headers=OTHER, json=extra).status_code == 200
    sent = []
    tick(engine, lambda *args: sent.append(args))
    assert sent == []
    observation(client, sensor_headers, "end", now + timedelta(seconds=10))
    tick(engine, lambda *args: sent.append(args))
    assert len(sent) == 2


def test_unrelated_user_cannot_list_or_cancel_renewed_request(service, browser_headers, sensor_headers, push_subscription):
    client, engine, _ = service
    start_request(service, browser_headers, sensor_headers, push_subscription)
    renew(client, push_subscription)
    now = datetime.now(UTC).replace(tzinfo=None)
    with engine.begin() as connection:
        connection.execute(insert(user).values(user_id=3, token_hash=hash_token("unrelated-token"),
            token_expires_at=now + timedelta(hours=1), created_at=now))
    unrelated = {"Authorization": "Bearer unrelated-token"}
    assert requests(client, unrelated) == []
    assert client.delete("/api/notifications/requests?machineId=washer-01", headers=unrelated).json()["cancelled"] == 0
    assert len(requests(client, OTHER)) == 1


@pytest.fixture
def push_cli(service, monkeypatch):
    _, engine, _ = service
    monkeypatch.setattr(test_push, "get_engine", lambda: engine)


def test_manual_push_is_dry_run_by_default(service, browser_headers, push_subscription, push_cli, monkeypatch, capsys):
    client, engine, _ = service
    sub_id = client.post("/api/push/subscriptions", headers=browser_headers, json=push_subscription).json()["subscriptionId"]
    monkeypatch.setattr(test_push, "send_push", lambda *args: pytest.fail("Unexpected push"))
    test_push.main(["--subscription-id", str(sub_id)])
    output = capsys.readouterr().out
    assert "No push sent" in output
    assert push_subscription["subscription"]["endpoint"] not in output
    assert push_subscription["subscription"]["keys"]["auth"] not in output
    with engine.connect() as connection:
        assert connection.execute(select(request)).first() is None
        assert connection.execute(select(delivery)).first() is None


@pytest.mark.parametrize("sub_id", ["0", "-1", "99999", "not-an-id"])
def test_manual_push_rejects_invalid_subscription(push_cli, monkeypatch, sub_id):
    monkeypatch.setattr(test_push, "send_push", lambda *args: pytest.fail("Unexpected push"))
    with pytest.raises(SystemExit):
        test_push.main(["--subscription-id", sub_id, "--send"])


def test_manual_push_missing_configuration(push_cli, monkeypatch):
    monkeypatch.setattr(test_push, "push_configured", lambda: False)
    monkeypatch.setattr(test_push, "get_engine", lambda: pytest.fail("Unexpected database access"))
    with pytest.raises(SystemExit, match="Configure VAPID"):
        test_push.main(["--subscription-id", "1", "--send"])


def test_manual_push_database_failure(push_cli, monkeypatch):
    def unavailable():
        raise RuntimeError("private database credentials")
    monkeypatch.setattr(test_push, "get_engine", unavailable)
    with pytest.raises(SystemExit, match="Database unavailable") as result:
        test_push.main(["--subscription-id", "1", "--send"])
    assert "credentials" not in str(result.value)


def test_manual_push_success_does_not_modify_real_notification(service, browser_headers, sensor_headers,
        push_subscription, push_cli, monkeypatch, capsys):
    _, engine, _ = service
    _, sub_id, _ = start_request(service, browser_headers, sensor_headers, push_subscription)
    sent = []
    monkeypatch.setattr(test_push, "send_push", lambda sub, payload: sent.append((sub, payload)))
    with engine.connect() as connection:
        before = dict(connection.execute(select(request)).mappings().one())
    test_push.main(["--subscription-id", str(sub_id), "--send"])
    assert len(sent) == 1 and sent[0][1]["tag"] == f"laundryhub-test-{sub_id}"
    assert "accepted by the push service" in capsys.readouterr().out
    with engine.connect() as connection:
        assert dict(connection.execute(select(request)).mappings().one()) == before
        assert connection.execute(select(delivery)).first() is None


@pytest.mark.parametrize("http_code", [None, 410])
def test_manual_push_reports_sanitized_failure(service, browser_headers, push_subscription,
        push_cli, monkeypatch, http_code):
    client, _, _ = service
    sub_id = client.post("/api/push/subscriptions", headers=browser_headers, json=push_subscription).json()["subscriptionId"]
    class Failed(Exception):
        response = type("Response", (), {"status_code": http_code})()
    def fail(*args):
        raise Failed("secret endpoint and keys")
    monkeypatch.setattr(test_push, "send_push", fail)
    with pytest.raises(SystemExit, match="Push failed") as result:
        test_push.main(["--subscription-id", str(sub_id), "--send"])
    assert "secret" not in str(result.value)
