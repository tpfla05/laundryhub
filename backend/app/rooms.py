from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import RowMapping, text
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.database import get_engine


router = APIRouter(prefix="/api/rooms", tags=["rooms"])
bearer = HTTPBearer(auto_error=False)

MachineStatus = Literal["available", "running", "finished", "offline"]
WashPhase = Literal["wash", "rinse", "spin"]
MACHINE_STATUSES: dict[str, MachineStatus] = {
    "available": "available",
    "running": "running",
    "finished": "finished",
    "offline": "offline",
    "사용 가능": "available",
    "사용 중": "running",
    "세탁 완료": "finished",
    "확인 불가": "offline",
}
WASH_PHASES: dict[str, WashPhase] = {
    "wash": "wash",
    "rinse": "rinse",
    "spin": "spin",
    "세탁": "wash",
    "헹굼": "rinse",
    "탈수": "spin",
}


class Machine(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True)

    id: str
    name: str
    status: MachineStatus
    phase: WashPhase | None
    layout_row: int
    layout_column: int
    last_seen: datetime | None
    cycle_id: int | None
    started_at: datetime | None
    estimated_end_at: datetime | None
    remaining_seconds: int | None
    total_seconds: int | None


class RoomStatus(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True)

    room_id: str
    updated_at: datetime | None
    report_url: str | None
    machines: list[Machine]


ACTIVE_TOKEN = text("""
    SELECT user_id
    FROM `user`
    WHERE token_hash = :token_hash AND token_expires_at > UTC_TIMESTAMP()
""")

ROOM = text("SELECT report_url FROM laundry_room WHERE room_id = :room_id")

MACHINES = text("""
    SELECT d.machine_number, d.layout_row, d.layout_column, d.status,
           d.last_received_at, c.cycle_id, c.current_stage,
           c.started_at, c.estimated_end_at
    FROM device AS d
    LEFT JOIN wash_cycle AS c ON c.cycle_id = (
        SELECT active.cycle_id
        FROM wash_cycle AS active
        WHERE active.device_id = d.device_id AND active.ended_at IS NULL
        ORDER BY active.started_at DESC, active.cycle_id DESC
        LIMIT 1
    )
    WHERE d.room_id = :room_id
    ORDER BY d.machine_number
""")


def unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="A valid Bearer token is required.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def as_utc(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None else None


def read_machine(row: RowMapping, now: datetime) -> Machine:
    number = row["machine_number"]
    last_seen = as_utc(row["last_received_at"])
    started_at = as_utc(row["started_at"])
    estimated_end_at = as_utc(row["estimated_end_at"])
    remaining_seconds = None
    total_seconds = None
    if estimated_end_at is not None:
        # The UI counts down from lastSeen when a sensor timestamp exists.
        remaining_seconds = max(0, int((estimated_end_at - (last_seen or now)).total_seconds()))
        if started_at is not None and estimated_end_at > started_at:
            total_seconds = int((estimated_end_at - started_at).total_seconds())

    return Machine(
        id=f"washer-{number:02d}",
        name=f"세탁기 {number:02d}",
        status=MACHINE_STATUSES.get(row["status"], "offline"),
        phase=WASH_PHASES.get(row["current_stage"]),
        layout_row=row["layout_row"],
        layout_column=row["layout_column"],
        last_seen=last_seen,
        cycle_id=row["cycle_id"],
        started_at=started_at,
        estimated_end_at=estimated_end_at,
        remaining_seconds=remaining_seconds,
        total_seconds=total_seconds,
    )


@router.get(
    "/narae-male",
    response_model=RoomStatus,
    responses={
        401: {"description": "Missing, invalid, or expired Bearer token"},
        404: {"description": "Configured laundry room not found"},
        503: {"description": "Database or room configuration unavailable"},
    },
)
def narae_male_status(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
) -> RoomStatus:
    if credentials is None:
        raise unauthorized()

    token_hash = sha256(credentials.credentials.encode("utf-8")).hexdigest()
    room_id = get_settings().narae_male_room_id

    try:
        engine = get_engine()
        with engine.connect() as connection:
            if connection.execute(ACTIVE_TOKEN, {"token_hash": token_hash}).scalar_one_or_none() is None:
                raise unauthorized()
            if room_id is None:
                raise HTTPException(503, "Set NARAE_MALE_ROOM_ID in backend/.env.")

            room = connection.execute(ROOM, {"room_id": room_id}).mappings().one_or_none()
            if room is None:
                raise HTTPException(404, "Laundry room not found.")

            now = datetime.now(UTC)
            machines = [
                read_machine(row, now)
                for row in connection.execute(MACHINES, {"room_id": room_id}).mappings()
            ]
    except (RuntimeError, SQLAlchemyError):
        raise HTTPException(503, "Database unavailable.") from None

    return RoomStatus(
        room_id="narae-male",
        updated_at=max((machine.last_seen for machine in machines if machine.last_seen), default=None),
        report_url=room["report_url"],
        machines=machines,
    )
