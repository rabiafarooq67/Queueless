"""SQLite access layer.

* Every request opens its own short-lived connection.
* Write operations run inside `BEGIN IMMEDIATE`, which takes SQLite's write lock up front.
  That makes "read the next waiting customer, then claim it" atomic, so two counters can
  never grab the same customer and two token requests can never get the same number.
"""
import os
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS queues (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    name                     TEXT    NOT NULL UNIQUE,
    prefix                   TEXT    NOT NULL UNIQUE,            -- token prefix, e.g. 'C' -> C001
    default_service_minutes  REAL    NOT NULL DEFAULT 5 CHECK (default_service_minutes > 0),
    last_number              INTEGER NOT NULL DEFAULT 0,         -- last token number issued
    created_at               TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS counters (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at  TEXT    NOT NULL
);

-- Which queues a counter is allowed to serve ("eligible" queues).
CREATE TABLE IF NOT EXISTS counter_queues (
    counter_id  INTEGER NOT NULL REFERENCES counters(id),
    queue_id    INTEGER NOT NULL REFERENCES queues(id),
    PRIMARY KEY (counter_id, queue_id)
);

CREATE TABLE IF NOT EXISTS customers (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    token          TEXT    NOT NULL UNIQUE,
    queue_id       INTEGER NOT NULL REFERENCES queues(id),
    customer_name  TEXT,
    priority       INTEGER NOT NULL DEFAULT 0 CHECK (priority IN (0, 1, 2)),  -- 0 NORMAL, 1 SPECIAL, 2 EMERGENCY
    status         TEXT    NOT NULL DEFAULT 'WAITING'
                   CHECK (status IN ('WAITING', 'PROCESSING', 'SERVED', 'SKIPPED', 'CANCELLED')),
    order_key      INTEGER NOT NULL,                              -- FIFO tie-breaker inside a priority level
    counter_id     INTEGER REFERENCES counters(id),
    created_at     TEXT    NOT NULL,
    called_at      TEXT,
    finished_at    TEXT
);

CREATE INDEX IF NOT EXISTS idx_customers_queue_status
    ON customers (queue_id, status, priority, order_key);

-- Database-level guarantee: a counter can serve at most ONE customer at a time.
CREATE UNIQUE INDEX IF NOT EXISTS uq_one_processing_per_counter
    ON customers (counter_id) WHERE status = 'PROCESSING';

-- One row per service attempt. Used to learn real average service times.
CREATE TABLE IF NOT EXISTS service_records (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id  INTEGER NOT NULL REFERENCES customers(id),
    counter_id   INTEGER NOT NULL REFERENCES counters(id),
    queue_id     INTEGER NOT NULL REFERENCES queues(id),
    started_at   TEXT    NOT NULL,
    ended_at     TEXT,
    outcome      TEXT CHECK (outcome IN ('SERVED', 'SKIPPED', 'CANCELLED'))
);

CREATE INDEX IF NOT EXISTS idx_service_counter_queue
    ON service_records (counter_id, queue_id, outcome, id);
"""


def db_path() -> str:
    return os.environ.get("QUEUELESS_DB", "queueless.db")


def connect() -> sqlite3.Connection:
    # isolation_level=None -> we control transactions explicitly.
    conn = sqlite3.connect(db_path(), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")  # readers don't block the writer
        conn.executescript(SCHEMA)
    finally:
        conn.close()


@contextmanager
def db(write: bool = False):
    """Yield a connection. With write=True the whole block is ONE atomic transaction."""
    conn = connect()
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        if write:
            conn.execute("COMMIT")
    except BaseException:
        if write and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
