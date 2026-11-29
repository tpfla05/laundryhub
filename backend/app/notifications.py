import base64
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from py_vapid import Vapid, VapidException
from sqlalchemy import insert, select, update

from app.auth import current_user
from app.config import get_settings
from app.database import get_engine
from app.iot import active_cycle, locked_device, utc_now
from app.schema import cycle, delivery, device, request, subscription, user

router = APIRouter(tags=["notifications"])
User = Annotated[int, Depends(current_user)]


def push_configured():
    settings = get_settings()
    return valid_vapid(settings.vapid_public_key, settings.vapid_private_key.get_secret_value(),
        settings.vapid_subject)


@lru_cache(maxsize=1)
def valid_vapid(public_key, private_key, subject):
    if not public_key or not private_key or not subject.startswith(("mailto:", "https://")):
        return False
    try:
        path = Path(private_key)
        if path.is_file():
            encoded = path.read_bytes()
            vapid = Vapid.from_pem(encoded) if b"-----BEGIN" in encoded else Vapid.from_der(encoded)
        else:
            vapid = Vapid.from_string(private_key)
        key = vapid.private_key
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
            return False
        derived = key.public_key().public_bytes(serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint)
        if derived != decode_key(public_key, 65):
            return False
        # Check the contact with the same signer used when sending real pushes.
        vapid.sign({"sub": subject, "aud": "https://fcm.googleapis.com"})
    except (OSError, TypeError, ValueError, UnsupportedAlgorithm, VapidException):
        return False
    return True


def decode_key(value, length):
    try:
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except (ValueError, base64.binascii.Error):
        raise ValueError("Invalid base64url push key") from None
    if len(decoded) != length:
        raise ValueError("Invalid push key length")
    return decoded


class PushKeys(BaseModel):
    p256dh: str = Field(max_length=255)
    auth: str = Field(max_length=255)

    @field_validator("p256dh")
    @classmethod
    def public_key(cls, value):
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode_key(value, 65))
        return value

    @field_validator("auth")
    @classmethod
    def auth_key(cls, value):
        decode_key(value, 16)
        return value


class PushSubscription(BaseModel):
    endpoint: str = Field(max_length=2048)
    keys: PushKeys

    @field_validator("endpoint")
    @classmethod
    def allowed_endpoint(cls, value):
        url = urlsplit(value)
        host = url.hostname or ""
        allowed = (host in {"fcm.googleapis.com", "web.push.apple.com"}
            or host.endswith(".push.services.mozilla.com") or host.endswith(".notify.windows.com"))
        if (url.scheme != "https" or not allowed or url.port not in (None, 443)
                or url.username or url.password or url.fragment):
            raise ValueError("Unsupported browser push provider")
        return value


class RegisterSubscription(BaseModel):
    subscription: PushSubscription


class NotificationRequest(BaseModel):
    machine_id: str = Field(alias="machineId", pattern=r"^washer-0?[1-9][0-9]*$", max_length=40)
    cycle_id: int | None = Field(default=None, alias="cycleId", gt=0)


@router.get("/api/push/config")
def config(user_id: User):
    if not push_configured():
        raise HTTPException(503, "Configure VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT.")
    return {"publicKey": get_settings().vapid_public_key}


@router.post("/api/push/subscriptions")
def register(body: RegisterSubscription, user_id: User):
    if not push_configured():
        raise HTTPException(503, "Web Push is not configured.")
    sub = body.subscription
    with get_engine().begin() as connection:
        owner = connection.execute(select(subscription.c.user_id).where(
            subscription.c.push_endpoint == sub.endpoint)).scalar_one_or_none()
        # Use the same user lock as request/cancel, including the previous owner.
        owners = {user_id, owner} - {None}
        connection.execute(select(user.c.user_id).where(user.c.user_id.in_(owners))
            .order_by(user.c.user_id).with_for_update()).all()
        existing = connection.execute(select(subscription).where(
            subscription.c.push_endpoint == sub.endpoint).with_for_update()).mappings().first()
        if existing and existing["user_id"] not in owners:
            raise HTTPException(409, "The push subscription changed. Register it again.")
        values = dict(user_id=user_id, push_endpoint=sub.endpoint, push_p256dh=sub.keys.p256dh,
            push_auth=sub.keys.auth, created_at=utc_now())
        if existing:
            if existing["user_id"] != user_id:
                transfer_pending(connection, existing, user_id)
            connection.execute(update(subscription).where(
                subscription.c.subscription_id == existing["subscription_id"]).values(**values))
            subscription_id = existing["subscription_id"]
        else:
            subscription_id = connection.execute(insert(subscription).values(**values)).inserted_primary_key[0]
        # Renewed requests may already have durable targets before the cycle ends.
        # A browser added while the cycle is running should still be included.
        live = connection.execute(select(request.c.request_id).select_from(request.join(cycle)).where(
            request.c.user_id == user_id, request.c.notification_status == "pending",
            cycle.c.ended_at.is_(None)).with_for_update()).scalars().all()
        for request_id in live:
            targets = connection.execute(select(delivery.c.subscription_id).where(
                delivery.c.request_id == request_id).with_for_update()).scalars().all()
            if targets and subscription_id not in targets:
                connection.execute(insert(delivery).values(request_id=request_id,
                    subscription_id=subscription_id, status="pending", attempts=0,
                    next_attempt_at=utc_now().replace(microsecond=0)))
    return {"subscriptionId": subscription_id}


def prepare_targets(connection, item):
    """Snapshot legacy requests before changing an endpoint's owner."""
    targets = connection.execute(select(delivery).where(
        delivery.c.request_id == item["request_id"]).with_for_update()).mappings().all()
    if not targets:
        subscriptions = connection.execute(select(subscription.c.subscription_id).where(
            subscription.c.user_id == item["user_id"]).with_for_update()).scalars().all()
        for sub_id in subscriptions:
            connection.execute(insert(delivery).values(request_id=item["request_id"],
                subscription_id=sub_id, status="pending", attempts=0,
                next_attempt_at=utc_now().replace(microsecond=0)))
        targets = connection.execute(select(delivery).where(
            delivery.c.request_id == item["request_id"])).mappings().all()
    return targets


def transfer_pending(connection, sub, user_id):
    """Move only this browser's targets; keep delivery IDs and active leases."""
    sources = connection.execute(select(request).where(request.c.user_id == sub["user_id"],
        request.c.notification_status == "pending").order_by(request.c.request_id)
        .with_for_update()).mappings().all()
    for source in sources:
        targets = prepare_targets(connection, source)
        moving = next((item for item in targets if item["subscription_id"] == sub["subscription_id"]), None)
        if moving is None:
            continue
        target = connection.execute(select(request).where(request.c.user_id == user_id,
            request.c.cycle_id == source["cycle_id"], request.c.notification_status == "pending")
            .order_by(request.c.request_id).limit(1).with_for_update()).mappings().first()
        if target is None and len(targets) == 1:
            connection.execute(update(request).where(request.c.request_id == source["request_id"])
                .values(user_id=user_id))
            continue
        if target is None:
            target_id = connection.execute(insert(request).values(user_id=user_id,
                cycle_id=source["cycle_id"], notification_status="pending",
                requested_at=source["requested_at"])).inserted_primary_key[0]
        else:
            target_id = target["request_id"]
            target_deliveries = prepare_targets(connection, target)
            if any(item["subscription_id"] == sub["subscription_id"] for item in target_deliveries):
                # Do not discard history or replace an in-flight lease in inconsistent legacy data.
                raise HTTPException(409, "Conflicting delivery history for this cycle.")
        connection.execute(update(delivery).where(delivery.c.delivery_id == moving["delivery_id"])
            .values(request_id=target_id))
        if len(targets) == 1:
            connection.execute(update(request).where(request.c.request_id == source["request_id"])
                .values(notification_status="cancelled"))


@router.post("/api/notifications/requests")
def request_notification(body: NotificationRequest, user_id: User):
    if not push_configured():
        raise HTTPException(503, "Web Push is not configured.")
    with get_engine().begin() as connection:
        connection.execute(select(user.c.user_id).where(user.c.user_id == user_id).with_for_update()).one()
        row, state = locked_device(connection, body.machine_id)
        active = active_cycle(connection, row["device_id"])
        if (active is None or row["status"] != "running" or not state["sensor_ok"]
                or row["last_received_at"] is None
                or row["last_received_at"] < utc_now() - timedelta(seconds=get_settings().device_offline_seconds)):
            raise HTTPException(409, "This machine has no live running cycle.")
        if body.cycle_id is not None and body.cycle_id != active["cycle_id"]:
            raise HTTPException(409, "The wash cycle has changed. Refresh and try again.")
        if not connection.execute(select(subscription.c.subscription_id).where(subscription.c.user_id == user_id)).first():
            raise HTTPException(409, "Register a push subscription first.")
        existing = connection.execute(select(request.c.request_id).where(request.c.user_id == user_id,
            request.c.cycle_id == active["cycle_id"], request.c.notification_status == "pending")).scalar_one_or_none()
        if existing is None:
            existing = connection.execute(insert(request).values(user_id=user_id, cycle_id=active["cycle_id"],
                notification_status="pending", requested_at=utc_now())).inserted_primary_key[0]
    return {"requestId": existing, "cycleId": active["cycle_id"], "status": "pending"}


@router.get("/api/notifications/requests")
def list_requests(user_id: User):
    with get_engine().connect() as connection:
        rows = connection.execute(select(request.c.request_id, request.c.cycle_id, device.c.machine_number)
            .select_from(request.join(cycle).join(device)).where(request.c.user_id == user_id,
                request.c.notification_status == "pending", cycle.c.ended_at.is_(None),
                device.c.room_id == get_settings().narae_male_room_id)).mappings().all()
    return {"requests": [{"requestId": row["request_id"], "cycleId": row["cycle_id"],
        "machineId": f"washer-{row['machine_number']:02d}"} for row in rows]}


@router.delete("/api/notifications/requests")
def cancel(user_id: User, machine_id: Annotated[str, Query(alias="machineId", pattern=r"^washer-0?[1-9][0-9]*$", max_length=40)]):
    with get_engine().begin() as connection:
        connection.execute(select(user.c.user_id).where(user.c.user_id == user_id).with_for_update()).one()
        ids = connection.execute(select(request.c.request_id).select_from(request.join(cycle).join(device))
            .where(request.c.user_id == user_id, request.c.notification_status == "pending",
                device.c.room_id == get_settings().narae_male_room_id,
                device.c.machine_number == int(machine_id.split("-")[-1]))).scalars().all()
        if ids:
            connection.execute(update(request).where(request.c.request_id.in_(ids)).values(notification_status="cancelled"))
            connection.execute(update(delivery).where(delivery.c.request_id.in_(ids),
                delivery.c.status.in_(["pending", "sending"])).values(status="cancelled"))
    return {"status": "cancelled", "cancelled": len(ids)}
