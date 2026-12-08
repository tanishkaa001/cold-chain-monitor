"""SQLite schema: sensors, readings, alerts and excursions."""
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

from . import config

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS sensors (
    mac            TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    location       TEXT NOT NULL DEFAULT '',
    min_temp       REAL NOT NULL,
    max_temp       REAL NOT NULL,
    alarm_delay_s  INTEGER NOT NULL DEFAULT 120,
    enabled        INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS readings (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    mac      TEXT NOT NULL,
    ts       TEXT NOT NULL,
    temp     REAL NOT NULL,
    hum      REAL,
    battery  REAL,
    rssi     INTEGER
);
CREATE INDEX IF NOT EXISTS idx_readings_mac_ts ON readings(mac, ts);
CREATE TABLE IF NOT EXISTS excursions (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    mac       TEXT NOT NULL,
    kind      TEXT NOT NULL CHECK (kind IN ('HIGH', 'LOW')),
    start_ts  TEXT NOT NULL,
    end_ts    TEXT,
    peak      REAL,
    limit_val REAL
);
CREATE INDEX IF NOT EXISTS idx_exc_mac ON excursions(mac, start_ts);
CREATE TABLE IF NOT EXISTS alerts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    mac        TEXT NOT NULL,
    ts         TEXT NOT NULL,
    kind       TEXT NOT NULL,          -- HIGH, LOW, RECOVERED, OFFLINE, ONLINE
    message    TEXT NOT NULL,
    value      REAL,
    excursion_id INTEGER,
    sent_via   TEXT NOT NULL DEFAULT '',
    ack_by     TEXT,
    ack_note   TEXT,
    ack_ts     TEXT
);
CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts(ts);
"""

DEMO_SENSORS = [
    # mac, name, location, min, max, alarm delay (s)
    ("CE6414CF6C61", "H4 Pro (real)", "Demo room", 18.0, 30.0, 60),
    ("7C31FAA3F6B0", "S05T (real)", "Demo room", 18.0, 30.0, 60),
    ("51A000000001", "Vaccine Fridge A", "Pharmacy - Ground floor", 2.0, 8.0, 120),
    ("51A000000002", "Vaccine Fridge B", "Pharmacy - Ground floor", 2.0, 8.0, 120),
    ("51A000000003", "Freezer C", "Warehouse - Bay 3", -25.0, -15.0, 180),
    ("51A000000004", "Cold Room D", "Warehouse - Dispatch", 0.0, 4.0, 180),
]


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def session():
    with _lock:
        conn = connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def init_db(seed: bool = True) -> None:
    with session() as c:
        c.executescript(SCHEMA)
        if seed and c.execute("SELECT COUNT(*) FROM sensors").fetchone()[0] == 0:
            c.executemany("INSERT INTO sensors (mac, name, location, min_temp, max_temp, alarm_delay_s)"
                          " VALUES (?, ?, ?, ?, ?, ?)", DEMO_SENSORS)


def ts(dt: datetime | None = None) -> str:
    return (dt or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")


def parse(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


def norm_mac(mac: str) -> str:
    return "".join(ch for ch in str(mac).upper() if ch in "0123456789ABCDEF")
