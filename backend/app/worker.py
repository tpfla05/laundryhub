"""Durable completion delivery. Run one or more workers: python -m app.worker."""

import json
import logging
import threading
from datetime import timedelta

from sqlalchemy import and_, insert, or_, select, update

from app.config import get_settings
from app.database import get_engine
from app.iot import utc_now
from app.notifications import push_configured
from app.schema import cycle, delivery, device, request, subscription

log = logging.getLogger(__name__)


def enqueue(engine):
    with engine.begin() as connection:
        requests = connection.execute(select(request).select_from(request.join(cycle)).where(
            request.c.notification_status == "pending", cycle.c.ended_at.is_not(None),
            cycle.c.current_stage == "end", ~select(delivery.c.delivery_id).where(
                delivery.c.request_id == request.c.request_id).exists()).order_by(request.c.request_id).limit(100)
            .with_for_update(skip_locked=True)).mappings().all()
        for item in requests:
            subscriptions = connection.execute(select(subscription.c.subscription_id).where(
                subscription.c.user_id == item["user_id"])).scalars().all()
            if not subscriptions:
                connection.execute(update(request).where(request.c.request_id == item["request_id"])
                    .values(notification_status="failed"))
            for sub_id in subscriptions:
                if not connection.execute(select(delivery.c.delivery_id).where(
                        delivery.c.request_id == item["request_id"], delivery.c.subscription_id == sub_id)).first():
                    connection.execute(insert(delivery).values(request_id=item["request_id"],
                        subscription_id=sub_id, status="pending", attempts=0,
                        # MySQL DATETIME(0) can round fractional seconds into the future.
                        next_attempt_at=utc_now().replace(microsecond=0)))


def send_push(sub, payload):
    from pywebpush import webpush

    settings = get_settings()
    webpush(subscription_info={"endpoint": sub["push_endpoint"],
        "keys": {"p256dh": sub["push_p256dh"], "auth": sub["push_auth"]}},
        data=json.dumps(payload, ensure_ascii=False),
        vapid_private_key=settings.vapid_private_key.get_secret_value(),
        vapid_claims={"sub": settings.vapid_subject}, ttl=3600, timeout=10)


def deliver_one(engine, sender=send_push):
    now = utc_now()
    max_attempts = get_settings().notification_max_attempts
    with engine.begin() as connection:
        item = connection.execute(select(delivery).select_from(delivery.join(request).join(cycle)).where(
            delivery.c.status.in_(["pending", "sending"]), delivery.c.next_attempt_at <= now,
            or_(request.c.notification_status != "pending",
                and_(cycle.c.ended_at.is_not(None), cycle.c.current_stage == "end")))
            .order_by(delivery.c.delivery_id).limit(1)
            .with_for_update(skip_locked=True)).mappings().one_or_none()
        if item is None:
            return False
        parent = connection.execute(select(request).where(request.c.request_id == item["request_id"])).mappings().one()
        sub = connection.execute(select(subscription).where(subscription.c.subscription_id == item["subscription_id"])).mappings().one()
        number = connection.execute(select(device.c.machine_number).select_from(cycle.join(device))
            .where(cycle.c.cycle_id == parent["cycle_id"])).scalar_one()
        if parent["notification_status"] != "pending" or sub["user_id"] != parent["user_id"]:
            connection.execute(update(delivery).where(delivery.c.delivery_id == item["delivery_id"]).values(status="cancelled"))
            return True
        if item["attempts"] >= max_attempts:
            connection.execute(update(delivery).where(delivery.c.delivery_id == item["delivery_id"]).values(
                status="failed", last_error=item["last_error"] or "Delivery attempt limit reached"))
            return True
        attempt = item["attempts"] + 1
        connection.execute(update(delivery).where(delivery.c.delivery_id == item["delivery_id"]).values(
            status="sending", attempts=attempt, next_attempt_at=now + timedelta(seconds=60)))
    payload = {"title": "LaundryHub · 세탁 종료", "body": f"세탁기 {number:02d}의 세탁이 완료되었습니다. 세탁물을 확인해 주세요.",
        "tag": f"done-{parent['cycle_id']}", "cycleId": parent["cycle_id"], "machineId": f"washer-{number:02d}"}
    outcome, error = "sent", None
    try:
        sender(sub, payload)
    except Exception as exc:
        response = getattr(exc, "response", None)
        code = getattr(response, "status_code", None)
        error = f"HTTP {code}" if code is not None else type(exc).__name__
        outcome = "failed" if code in (404, 410) or attempt >= max_attempts else "pending"
        log.warning("Push delivery %s attempt %s: %s", item["delivery_id"], attempt, error)
    with engine.begin() as connection:
        # Cancellation or another lease must not be overwritten by a stale response.
        connection.execute(update(delivery).where(delivery.c.delivery_id == item["delivery_id"],
            delivery.c.status == "sending", delivery.c.attempts == attempt).values(status=outcome,
                last_error=error, next_attempt_at=utc_now() + timedelta(seconds=min(3600, 5 * 2 ** attempt))))
    return True


def finalize(engine):
    with engine.begin() as connection:
        pending = connection.execute(select(request.c.request_id).select_from(request.join(cycle)).where(
            request.c.notification_status == "pending", cycle.c.ended_at.is_not(None))
            .limit(100).with_for_update(skip_locked=True)).scalars().all()
        for request_id in pending:
            states = connection.execute(select(delivery.c.status).where(delivery.c.request_id == request_id)).scalars().all()
            if states and all(state in ("sent", "failed", "cancelled") for state in states):
                sent = "sent" in states
                connection.execute(update(request).where(request.c.request_id == request_id).values(
                    notification_status="sent" if sent else "failed", sent_at=utc_now() if sent else None))


def tick(engine=None, sender=send_push):
    engine = engine or get_engine()
    enqueue(engine)
    for _ in range(100):
        if not deliver_one(engine, sender):
            break
    finalize(engine)


def run(stop):
    if not push_configured():
        log.warning("Push worker disabled until VAPID settings are supplied.")
        return
    while not stop.is_set():
        try:
            tick()
        except Exception:
            log.exception("Notification worker tick failed; will retry")
        stop.wait(get_settings().notification_poll_seconds)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        run(threading.Event())
    except KeyboardInterrupt:
        pass
