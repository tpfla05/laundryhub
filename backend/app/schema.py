"""Shared table definitions; create_all adds missing tables without replacing data."""

from sqlalchemy import (
    BigInteger, Column, DateTime, Float, ForeignKey, Integer, LargeBinary,
    MetaData, String, Table, Text, UniqueConstraint,
)

metadata = MetaData()
ID = BigInteger().with_variant(Integer, "sqlite")


def pk(name):
    return Column(name, ID, primary_key=True, autoincrement=True)


school = Table("school", metadata, pk("school_id"), Column("school_name", String(100), nullable=False))
dormitory = Table("dormitory", metadata, pk("dormitory_id"),
    Column("school_id", ID, ForeignKey("school.school_id"), nullable=False),
    Column("dormitory_name", String(100), nullable=False), Column("dormitory_type", String(10), nullable=False))
room = Table("laundry_room", metadata, pk("room_id"),
    Column("dormitory_id", ID, ForeignKey("dormitory.dormitory_id"), nullable=False),
    Column("room_name", String(50), nullable=False), Column("floor", String(10), nullable=False),
    Column("report_url", String(500)))
device = Table("device", metadata, pk("device_id"),
    Column("room_id", ID, ForeignKey("laundry_room.room_id"), nullable=False),
    Column("machine_number", Integer, nullable=False), Column("layout_row", Integer, nullable=False),
    Column("layout_column", Integer, nullable=False), Column("status", String(20), nullable=False),
    Column("last_received_at", DateTime), UniqueConstraint("room_id", "machine_number"))
sensor_log = Table("sensor_log", metadata, pk("log_id"),
    Column("device_id", ID, ForeignKey("device.device_id"), nullable=False),
    Column("vibration_rms", Float, nullable=False), Column("dominant_frequency", Float, nullable=False),
    Column("measured_at", DateTime, nullable=False))
cycle = Table("wash_cycle", metadata, pk("cycle_id"),
    Column("device_id", ID, ForeignKey("device.device_id"), nullable=False), Column("wash_mode", String(30)),
    Column("current_stage", String(20), nullable=False), Column("started_at", DateTime, nullable=False),
    Column("estimated_end_at", DateTime), Column("ended_at", DateTime))
user = Table("user", metadata, pk("user_id"), Column("token_hash", String(64), nullable=False, unique=True),
    Column("token_expires_at", DateTime, nullable=False), Column("created_at", DateTime, nullable=False))
subscription = Table("push_subscription", metadata, pk("subscription_id"),
    Column("user_id", ID, ForeignKey("user.user_id"), nullable=False), Column("push_endpoint", Text, nullable=False),
    Column("push_p256dh", String(255), nullable=False), Column("push_auth", String(255), nullable=False),
    Column("created_at", DateTime, nullable=False))
request = Table("notification_request", metadata, pk("request_id"),
    Column("user_id", ID, ForeignKey("user.user_id"), nullable=False),
    Column("cycle_id", ID, ForeignKey("wash_cycle.cycle_id"), nullable=False),
    Column("notification_status", String(20), nullable=False), Column("requested_at", DateTime, nullable=False),
    Column("sent_at", DateTime))

# New state is separate from the existing tables so upgrades never need ALTER TABLE.
runtime = Table("device_runtime", metadata,
    Column("device_id", ID, ForeignKey("device.device_id"), primary_key=True),
    Column("boot_id", String(64)), Column("last_observed_at", DateTime),
    Column("sensor_ok", Integer, nullable=False, default=1),
    Column("candidate_stage", String(20)), Column("candidate_count", Integer, nullable=False, default=0),
    Column("last_prediction_at", DateTime))
receipt = Table("iot_receipt", metadata,
    Column("device_id", ID, ForeignKey("device.device_id"), primary_key=True),
    Column("boot_id", String(64), primary_key=True), Column("event_key", String(100), primary_key=True),
    Column("measured_at", DateTime, nullable=False))
block = Table("sensor_block", metadata,
    Column("device_id", ID, ForeignKey("device.device_id"), primary_key=True),
    Column("boot_id", String(64), primary_key=True), Column("seq", BigInteger, primary_key=True),
    Column("uptime_ms", BigInteger, nullable=False), Column("flags", Integer, nullable=False),
    Column("samples", LargeBinary, nullable=False), Column("received_at", DateTime, nullable=False))
delivery = Table("notification_delivery", metadata, pk("delivery_id"),
    Column("request_id", ID, ForeignKey("notification_request.request_id"), nullable=False),
    Column("subscription_id", ID, ForeignKey("push_subscription.subscription_id"), nullable=False),
    Column("status", String(20), nullable=False), Column("attempts", Integer, nullable=False, default=0),
    Column("next_attempt_at", DateTime, nullable=False), Column("last_error", String(100)),
    UniqueConstraint("request_id", "subscription_id"))


def initialize(engine):
    metadata.create_all(engine)


if __name__ == "__main__":
    from app.database import get_engine
    initialize(get_engine())
    print("Missing tables created; existing rows preserved.")
