"""Authenticated sensor ingestion with durable deduplication and per-device serialization."""

import hmac
import logging
import re
import struct
import zlib
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.database import get_engine
from app.inference import FEATURES, PHASES, extract_features, get_bundle, predict
from app.schema import block, cycle, device, receipt, request as notification_request, runtime

log = logging.getLogger(__name__)
MAX_BODY = 4 * 1024 * 1024
HEAD = struct.Struct("<4sIIHH")
EVENT = struct.Struct("<BBHII")
RECORD = struct.Struct("<HBBIIIHHI")
RECORD_SIZE = 1224


def sensor_auth(x_token: Annotated[str | None, Header()] = None):
    expected = get_settings().iot_token.get_secret_value()
    if not expected:
        raise HTTPException(503, "Set IOT_TOKEN before ingesting sensor data.")
    if not x_token or not hmac.compare_digest(x_token.encode(), expected.encode()):
        raise HTTPException(401, "Invalid sensor token.")


router = APIRouter(prefix="/api/iot", tags=["iot"], dependencies=[Depends(sensor_auth)])


def utc_now():
    return datetime.now(UTC).replace(tzinfo=None)


def measured_time(value: datetime):
    if value.tzinfo is None:
        raise ValueError("measuredAt/receivedAt must include a timezone")
    return value.astimezone(UTC).replace(tzinfo=None)


class Observation(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    device: str = Field(pattern=r"^washer-0?[1-9][0-9]*$", max_length=40)
    boot_id: str = Field(alias="bootId", min_length=1, max_length=64)
    event_id: str = Field(alias="eventId", min_length=1, max_length=80)
    measured_at: datetime = Field(alias="measuredAt")
    event: Literal["start", "rinse", "spin", "high", "end", "cleared"] | None = None
    features: dict[str, float] | None = None

    @field_validator("measured_at")
    @classmethod
    def timezone_required(cls, value):
        measured_time(value)
        return value

    @field_validator("features")
    @classmethod
    def feature_schema(cls, value):
        import math
        if value is not None and (set(value) != set(FEATURES) or any(not math.isfinite(v) for v in value.values())):
            raise ValueError("features must contain the exact finite model feature columns")
        return value


class Heartbeat(BaseModel):
    device: str = Field(pattern=r"^washer-0?[1-9][0-9]*$", max_length=40)
    sensor_ok: bool = True
    received_at: datetime | None = Field(default=None, alias="receivedAt")

    @field_validator("received_at")
    @classmethod
    def timezone_required(cls, value):
        if value is not None:
            measured_time(value)
        return value


def locked_device(connection, name):
    number = int(name.split("-")[-1])
    room_id = get_settings().narae_male_room_id
    if room_id is None:
        raise HTTPException(503, "Set NARAE_MALE_ROOM_ID.")
    row = connection.execute(select(device).where(device.c.room_id == room_id,
        device.c.machine_number == number).with_for_update()).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Sensor device is not registered in this room.")
    state = connection.execute(select(runtime).where(runtime.c.device_id == row["device_id"])).mappings().one_or_none()
    if state is None:
        connection.execute(insert(runtime).values(device_id=row["device_id"], sensor_ok=1, candidate_count=0))
        state = connection.execute(select(runtime).where(runtime.c.device_id == row["device_id"])).mappings().one()
    return row, dict(state)


def active_cycle(connection, device_id):
    return connection.execute(select(cycle).where(cycle.c.device_id == device_id,
        cycle.c.ended_at.is_(None)).order_by(cycle.c.cycle_id.desc()).limit(1)).mappings().one_or_none()


def seen(connection, device_id, boot, key, when):
    query = select(receipt).where(receipt.c.device_id == device_id, receipt.c.boot_id == boot,
        receipt.c.event_key == key)
    if connection.execute(query).first():
        return True
    connection.execute(insert(receipt).values(device_id=device_id, boot_id=boot, event_key=key, measured_at=when))
    return False


def estimate(stage, when):
    try:
        seconds = get_bundle().get("remaining_seconds", {}).get(stage)
        return when + timedelta(seconds=seconds) if seconds is not None else None
    except (OSError, ValueError, RuntimeError, ImportError):
        return None


def apply_observation(connection, row, state, boot, when, event=None, features=None):
    device_id = row["device_id"]
    # Old uploads must never rewind a newer cycle, including uploads from an old boot.
    if state["last_observed_at"] is not None and when <= state["last_observed_at"]:
        return "stale"
    active = active_cycle(connection, device_id)
    if state["boot_id"] not in (None, boot):
        state.update(candidate_stage=None, candidate_count=0, last_prediction_at=None)
        if active:
            connection.execute(update(cycle).where(cycle.c.cycle_id == active["cycle_id"]).values(
                current_stage="interrupted", ended_at=when, estimated_end_at=None))
            connection.execute(update(notification_request).where(
                notification_request.c.cycle_id == active["cycle_id"],
                notification_request.c.notification_status == "pending").values(notification_status="cancelled"))
            active = None
        connection.execute(update(device).where(device.c.device_id == device_id).values(status="offline"))
    state.update(boot_id=boot, last_observed_at=when)
    if event == "start" and active is None:
        connection.execute(insert(cycle).values(device_id=device_id, current_stage="wash",
            started_at=when, estimated_end_at=estimate("wash", when)))
        connection.execute(update(device).where(device.c.device_id == device_id).values(status="running"))
        state.update(candidate_stage=None, candidate_count=0, last_prediction_at=None)
        active = active_cycle(connection, device_id)
    if event == "cleared" and active is None:
        connection.execute(update(device).where(device.c.device_id == device_id).values(status="available"))
    stage = "spin" if event == "high" else event
    if stage not in ("rinse", "spin", "end"):
        stage = None
    if features is not None and active:
        bundle = get_bundle()
        prediction, confidence = predict(features)
        current = PHASES.index(active["current_stage"])
        next_stage = PHASES[min(current + 1, len(PHASES) - 1)]
        previous = state["last_prediction_at"]
        continuous = previous is not None and abs((when - previous).total_seconds() - bundle["window_seconds"]) <= 2
        count = state["candidate_count"] if continuous and state["candidate_stage"] == next_stage else 0
        count = count + 1 if prediction == next_stage and confidence >= bundle["threshold"] else 0
        state.update(candidate_stage=next_stage if count else None, candidate_count=count, last_prediction_at=when)
        if count >= bundle["confirmations"]:
            stage = next_stage
    if stage and active:
        if stage == "end":
            connection.execute(update(cycle).where(cycle.c.cycle_id == active["cycle_id"]).values(
                current_stage="end", ended_at=when, estimated_end_at=when))
            connection.execute(update(device).where(device.c.device_id == device_id).values(status="finished"))
        elif event == "high":
            # High-speed spin refines the ETA within the existing spin phase.
            remaining = timedelta(seconds=get_settings().high_spin_remaining_seconds)
            connection.execute(update(cycle).where(cycle.c.cycle_id == active["cycle_id"]).values(
                current_stage="spin", estimated_end_at=when + remaining))
        elif PHASES.index(stage) > PHASES.index(active["current_stage"]):
            connection.execute(update(cycle).where(cycle.c.cycle_id == active["cycle_id"]).values(
                current_stage=stage, estimated_end_at=estimate(stage, when)))
        state.update(candidate_stage=None, candidate_count=0)
    connection.execute(update(runtime).where(runtime.c.device_id == device_id).values(
        **{key: value for key, value in state.items() if key != "device_id"}))
    return "accepted"


def touch(connection, row, when):
    if row["last_received_at"] is None or row["last_received_at"] < when:
        connection.execute(update(device).where(device.c.device_id == row["device_id"]).values(last_received_at=when))


@router.post("/observations")
def observations(item: Observation):
    if item.event is None and item.features is None:
        raise HTTPException(422, "Provide event or features.")
    when = measured_time(item.measured_at)
    if when > utc_now() + timedelta(seconds=30):
        raise HTTPException(422, "Measurement is in the future.")
    try:
        if item.features is not None:
            get_bundle()
        with get_engine().begin() as connection:
            row, state = locked_device(connection, item.device)
            if seen(connection, row["device_id"], item.boot_id, "o:" + item.event_id, when):
                return {"status": "duplicate"}
            result = apply_observation(connection, row, state, item.boot_id, when, item.event, item.features)
            touch(connection, row, when)
        return {"status": result}
    except (RuntimeError, SQLAlchemyError, OSError, ValueError, ImportError):
        log.exception("Observation ingestion unavailable")
        raise HTTPException(503, "Database or model unavailable.") from None


@router.post("/heartbeat")
def heartbeat(item: Heartbeat):
    when = measured_time(item.received_at) if item.received_at else utc_now()
    if when > utc_now() + timedelta(seconds=30):
        raise HTTPException(422, "Heartbeat is in the future.")
    try:
        with get_engine().begin() as connection:
            row, state = locked_device(connection, item.device)
            if row["last_received_at"] is None or when >= row["last_received_at"]:
                touch(connection, row, when)
                connection.execute(update(runtime).where(runtime.c.device_id == row["device_id"]).values(
                    sensor_ok=int(item.sensor_ok)))
        return {"status": "accepted"}
    except (RuntimeError, SQLAlchemyError):
        raise HTTPException(503, "Database unavailable.") from None


def parse_raw(body):
    if len(body) < HEAD.size:
        raise ValueError("Incomplete header")
    magic, boot, now_ms, nrec, nev = HEAD.unpack_from(body)
    if magic != b"LHR1" or len(body) != HEAD.size + nev * EVENT.size + nrec * RECORD_SIZE:
        raise ValueError("Invalid LHR1 packet")
    events = []
    offset = HEAD.size
    for _ in range(nev):
        kind, code, reserved, seq, ms = EVENT.unpack_from(body, offset)
        offset += EVENT.size
        if ms <= now_ms and kind in (1, 2, 3):
            events.append((kind, code, seq, ms))
    blocks, bad = [], 0
    for _ in range(nrec):
        record = body[offset:offset + RECORD_SIZE]
        offset += RECORD_SIZE
        magic, version, flags, seq, t0, t1, n, overflow, crc = RECORD.unpack_from(record)
        if (magic != 0x484C or n != 200 or t0 > now_ms
                or zlib.crc32(record[:20] + b"\0\0\0\0" + record[24:]) != crc):
            bad += 1
            continue
        blocks.append((seq, t0, flags, record[24:]))
    return f"{boot:08X}", now_ms, events, blocks, bad


async def bounded_body(request):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY:
            raise HTTPException(413, "Sensor packet exceeds 4 MiB.")
    return bytes(body)


@router.post("/raw")
async def raw(request: Request, x_device: Annotated[str, Header()],
              x_received_at: Annotated[datetime | None, Header()] = None):
    body = await bounded_body(request)
    try:
        boot, now_ms, events, blocks, bad = parse_raw(body)
        received = measured_time(x_received_at) if x_received_at else utc_now()
        if received > utc_now() + timedelta(seconds=30):
            raise ValueError("Packet timestamp is in the future")
        # Canonical sensor IDs match the existing firmware's washer-1 names.
        if not re.fullmatch(r"washer-0?[1-9][0-9]*", x_device):
            raise ValueError("Invalid X-Device")
    except (ValueError, struct.error) as exc:
        raise HTTPException(422, str(exc)) from None
    # Keep CPU-bound inference and synchronous MySQL work off the ASGI loop.
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(ingest_raw, x_device, boot, now_ms, events, blocks, bad, received)


def ingest_raw(name, boot, now_ms, events, blocks, bad, received):
    model_error = None
    try:
        bundle = get_bundle()
    except (OSError, RuntimeError, ValueError, ImportError):
        bundle = None
        model_error = "unavailable"
    offset = received - timedelta(milliseconds=now_ms)
    try:
        with get_engine().begin() as connection:
            row, state = locked_device(connection, name)
            device_id = row["device_id"]
            new = 0
            for seq, t0, flags, samples in blocks:
                if not connection.execute(select(block.c.seq).where(block.c.device_id == device_id,
                        block.c.boot_id == boot, block.c.seq == seq)).first():
                    connection.execute(insert(block).values(device_id=device_id, boot_id=boot, seq=seq,
                        uptime_ms=t0, flags=flags, samples=samples, received_at=received))
                    new += 1
            actions = [(ms, f"e:{kind}:{code}:{seq}:{ms}", {1: "start", 2: "spin", 3: "end"}[kind], None)
                for kind, code, seq, ms in events]
            if bundle:
                import numpy as np
                window_ms = bundle["window_seconds"] * 1000
                stored = connection.execute(select(block).where(block.c.device_id == device_id,
                    block.c.boot_id == boot, block.c.uptime_ms >= max(0, now_ms - 4 * window_ms),
                    block.c.uptime_ms < (now_ms // window_ms) * window_ms).order_by(block.c.seq)).mappings().all()
                groups = {}
                for rec in stored:
                    groups.setdefault(rec["uptime_ms"] // window_ms, []).append(rec)
                for bucket, records in sorted(groups.items()):
                    key = f"w:{bundle['window_seconds']}:{bucket}"
                    if connection.execute(select(receipt).where(receipt.c.device_id == device_id,
                            receipt.c.boot_id == boot, receipt.c.event_key == key)).first():
                        continue
                    # Match training's minimum 80% coverage and reject FIFO overflows.
                    if len(records) * 200 < .8 * bundle["sample_rate_hz"] * bundle["window_seconds"] or any(r["flags"] & 8 for r in records):
                        continue
                    values = np.concatenate([np.frombuffer(r["samples"], dtype="<i2").reshape(-1, 3) for r in records])
                    features = extract_features(values, bundle["sample_rate_hz"])
                    actions.append(((bucket + 1) * window_ms, key, None, features))
            for ms, key, event, features in sorted(actions, key=lambda action: action[0]):
                when = offset + timedelta(milliseconds=ms)
                if not seen(connection, device_id, boot, key, when):
                    apply_observation(connection, row, state, boot, when, event, features)
            touch(connection, row, received)
            # Raw files remain archived by the collector; MySQL keeps only the inference buffer.
            connection.execute(delete(block).where(block.c.device_id == device_id,
                block.c.received_at < utc_now() - timedelta(days=1)))
            connection.execute(delete(receipt).where(receipt.c.device_id == device_id,
                receipt.c.measured_at < utc_now() - timedelta(days=7)))
        return {"status": "accepted", "newBlocks": new, "badBlocks": bad, "model": model_error or "ready"}
    except (SQLAlchemyError, RuntimeError, OSError, ValueError, ImportError):
        log.exception("Raw ingestion unavailable")
        raise HTTPException(503, "Database or model unavailable.") from None
