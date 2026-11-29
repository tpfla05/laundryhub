-- LaundryHub development schema for MySQL 8.0.
-- Existing tables and data are preserved; this script does not migrate them.
-- Source: team 6 interim report, database requirements (pages 37-40).
-- After running this base schema, run `python -m app.schema` from backend/
-- to add the sensor runtime/deduplication and durable push delivery tables.

CREATE DATABASE IF NOT EXISTS laundryhub
    DEFAULT CHARACTER SET utf8mb4;

USE laundryhub;

CREATE TABLE IF NOT EXISTS school (
    school_id BIGINT NOT NULL AUTO_INCREMENT,
    school_name VARCHAR(100) NOT NULL,
    PRIMARY KEY (school_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS dormitory (
    dormitory_id BIGINT NOT NULL AUTO_INCREMENT,
    school_id BIGINT NOT NULL,
    dormitory_name VARCHAR(100) NOT NULL,
    dormitory_type VARCHAR(10) NOT NULL,
    PRIMARY KEY (dormitory_id),
    CONSTRAINT fk_dormitory_school
        FOREIGN KEY (school_id) REFERENCES school (school_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS laundry_room (
    room_id BIGINT NOT NULL AUTO_INCREMENT,
    dormitory_id BIGINT NOT NULL,
    room_name VARCHAR(50) NOT NULL,
    floor VARCHAR(10) NOT NULL,
    report_url VARCHAR(500) NULL,
    PRIMARY KEY (room_id),
    CONSTRAINT fk_laundry_room_dormitory
        FOREIGN KEY (dormitory_id) REFERENCES dormitory (dormitory_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS device (
    device_id BIGINT NOT NULL AUTO_INCREMENT,
    room_id BIGINT NOT NULL,
    machine_number INT NOT NULL,
    layout_row INT NOT NULL,
    layout_column INT NOT NULL,
    status VARCHAR(20) NOT NULL,
    last_received_at DATETIME NULL,
    PRIMARY KEY (device_id),
    UNIQUE KEY uq_device_room_machine (room_id, machine_number),
    CONSTRAINT fk_device_room
        FOREIGN KEY (room_id) REFERENCES laundry_room (room_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sensor_log (
    log_id BIGINT NOT NULL AUTO_INCREMENT,
    device_id BIGINT NOT NULL,
    vibration_rms FLOAT NOT NULL,
    dominant_frequency FLOAT NOT NULL,
    measured_at DATETIME NOT NULL,
    PRIMARY KEY (log_id),
    KEY idx_sensor_log_device_measured (device_id, measured_at),
    CONSTRAINT fk_sensor_log_device
        FOREIGN KEY (device_id) REFERENCES device (device_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS wash_cycle (
    cycle_id BIGINT NOT NULL AUTO_INCREMENT,
    device_id BIGINT NOT NULL,
    wash_mode VARCHAR(30) NULL,
    current_stage VARCHAR(20) NOT NULL,
    started_at DATETIME NOT NULL,
    estimated_end_at DATETIME NULL,
    ended_at DATETIME NULL,
    PRIMARY KEY (cycle_id),
    KEY idx_wash_cycle_device_started (device_id, started_at),
    CONSTRAINT fk_wash_cycle_device
        FOREIGN KEY (device_id) REFERENCES device (device_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS `user` (
    user_id BIGINT NOT NULL AUTO_INCREMENT,
    token_hash VARCHAR(64) NOT NULL,
    token_expires_at DATETIME NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id),
    UNIQUE KEY uq_user_token_hash (token_hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS push_subscription (
    subscription_id BIGINT NOT NULL AUTO_INCREMENT,
    user_id BIGINT NOT NULL,
    push_endpoint TEXT NOT NULL,
    push_p256dh VARCHAR(255) NOT NULL,
    push_auth VARCHAR(255) NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (subscription_id),
    CONSTRAINT fk_push_subscription_user
        FOREIGN KEY (user_id) REFERENCES `user` (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS notification_request (
    request_id BIGINT NOT NULL AUTO_INCREMENT,
    user_id BIGINT NOT NULL,
    cycle_id BIGINT NOT NULL,
    notification_status VARCHAR(20) NOT NULL,
    requested_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    sent_at DATETIME NULL,
    PRIMARY KEY (request_id),
    KEY idx_notification_request_cycle_status (cycle_id, notification_status),
    CONSTRAINT fk_notification_request_user
        FOREIGN KEY (user_id) REFERENCES `user` (user_id),
    CONSTRAINT fk_notification_request_cycle
        FOREIGN KEY (cycle_id) REFERENCES wash_cycle (cycle_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

SHOW TABLES;
