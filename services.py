"""Business logic. Every function receives an open connection; routers decide read vs write.

Ordering rule used everywhere:  higher priority first, then first-come-first-served
(ORDER BY priority DESC, order_key ASC).
"""
import heapq
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Optional

from .errors import Conflict, NotFound
from .schemas import Priority

PRIORITY_TO_INT = {"NORMAL": 0, "SPECIAL": 1, "EMERGENCY": 2}
INT_TO_PRIORITY = {v: k for k, v in PRIORITY_TO_INT.items()}
TERMINAL = {"SERVED", "SKIPPED", "CANCELLED"}

# A counter's own measured average is trusted only after this many completed services.
MIN_SAMPLES = 3
# ...and only the most recent N services are used, so the estimate adapts to change.
SAMPLE_WINDOW = 20

ORDER_SQL = "ORDER BY priority DESC, order_key ASC"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


# --------------------------------------------------------------------------- queues
def _queue_dict(row) -> dict:
    return {
        "id": row["id"], "name": row["name"], "prefix": row["prefix"],
        "default_service_minutes": row["default_service_minutes"],
        "tokens_issued": row["last_number"], "created_at": row["created_at"],
    }


def get_queue_row(conn, queue_id: int):
    row = conn.execute("SELECT * FROM queues WHERE id = ?", (queue_id,)).fetchone()
    if not row:
        raise NotFound(f"Queue {queue_id} not found")
    return row


def create_queue(conn, name: str, prefix: str, default_minutes: float) -> dict:
    try:
        cur = conn.execute(
            "INSERT INTO queues (name, prefix, default_service_minutes, created_at) VALUES (?,?,?,?)",
            (name.strip(), prefix.upper(), default_minutes, _iso(utcnow())))
    except sqlite3.IntegrityError:
        raise Conflict("A queue with this name or prefix already exists")
    return _queue_dict(get_queue_row(conn, cur.lastrowid))


def list_queues(conn) -> list[dict]:
    return [_queue_dict(r) for r in conn.execute("SELECT * FROM queues ORDER BY id")]


def get_queue(conn, queue_id: int) -> dict:
    return _queue_dict(get_queue_row(conn, queue_id))


def update_queue(conn, queue_id: int, default_minutes: float) -> dict:
    get_queue_row(conn, queue_id)
    conn.execute("UPDATE queues SET default_service_minutes = ? WHERE id = ?", (default_minutes, queue_id))
    return get_queue(conn, queue_id)


# --------------------------------------------------------------------------- counters
def get_counter_row(conn, counter_id: int):
    row = conn.execute("SELECT * FROM counters WHERE id = ?", (counter_id,)).fetchone()
    if not row:
        raise NotFound(f"Counter {counter_id} not found")
    return row


def counter_queue_ids(conn, counter_id: int) -> list[int]:
    return [r["queue_id"] for r in conn.execute(
        "SELECT queue_id FROM counter_queues WHERE counter_id = ? ORDER BY queue_id", (counter_id,))]


def _counter_dict(conn, row) -> dict:
    current = conn.execute(
        "SELECT token FROM customers WHERE counter_id = ? AND status = 'PROCESSING'", (row["id"],)).fetchone()
    return {
        "id": row["id"], "name": row["name"], "is_active": bool(row["is_active"]),
        "queue_ids": counter_queue_ids(conn, row["id"]),
        "current_token": current["token"] if current else None,
    }


def create_counter(conn, name: str, queue_ids: list[int]) -> dict:
    for qid in set(queue_ids):
        get_queue_row(conn, qid)
    try:
        cur = conn.execute("INSERT INTO counters (name, created_at) VALUES (?, ?)",
                           (name.strip(), _iso(utcnow())))
    except sqlite3.IntegrityError:
        raise Conflict("A counter with this name already exists")
    for qid in sorted(set(queue_ids)):
        conn.execute("INSERT INTO counter_queues (counter_id, queue_id) VALUES (?, ?)", (cur.lastrowid, qid))
    return _counter_dict(conn, get_counter_row(conn, cur.lastrowid))


def list_counters(conn) -> list[dict]:
    return [_counter_dict(conn, r) for r in conn.execute("SELECT * FROM counters ORDER BY id")]


def get_counter(conn, counter_id: int) -> dict:
    return _counter_dict(conn, get_counter_row(conn, counter_id))


def set_counter_active(conn, counter_id: int, active: bool) -> dict:
    counter = get_counter_row(conn, counter_id)
    if not active:
        busy = conn.execute(
            "SELECT token FROM customers WHERE counter_id = ? AND status = 'PROCESSING'", (counter_id,)).fetchone()
        if busy:
            raise Conflict(f"Counter is serving {busy['token']}. Mark it SERVED/SKIPPED/CANCELLED first.")
    conn.execute("UPDATE counters SET is_active = ? WHERE id = ?", (1 if active else 0, counter["id"]))
    return get_counter(conn, counter_id)


# --------------------------------------------------------------------------- estimation
def _average_minutes(conn, counter_id: int, queue_id: int, default: float) -> float:
    """Average of this counter's most recent SERVED durations for this queue.
    Falls back to the queue's default until MIN_SAMPLES real services exist."""
    rows = conn.execute(
        "SELECT started_at, ended_at FROM service_records "
        "WHERE counter_id = ? AND queue_id = ? AND outcome = 'SERVED' AND ended_at IS NOT NULL "
        "ORDER BY id DESC LIMIT ?", (counter_id, queue_id, SAMPLE_WINDOW)).fetchall()
    durations = [(_parse(r["ended_at"]) - _parse(r["started_at"])).total_seconds() / 60 for r in rows]
    if len(durations) < MIN_SAMPLES:
        return default
    return max(sum(durations) / len(durations), 0.1)


def compute_queue_estimates(conn, queue_id: int) -> dict:
    """Simulate the queue.

    Each ACTIVE counter that may serve this queue is a 'slot' that becomes free after the
    remaining time of whoever it is serving right now (average service time of that counter
    minus time already spent, never below 0). Waiting customers, in priority/FIFO order, are
    assigned one by one to the slot that frees up first; the time that slot becomes free is
    that customer's estimated wait, and the slot is then busy for that counter's average.
    """
    queue = get_queue_row(conn, queue_id)
    now = utcnow()
    counters = conn.execute(
        "SELECT c.id FROM counters c JOIN counter_queues cq ON cq.counter_id = c.id "
        "WHERE cq.queue_id = ? AND c.is_active = 1 ORDER BY c.id", (queue_id,)).fetchall()

    slots = []
    for c in counters:
        avg = _average_minutes(conn, c["id"], queue_id, queue["default_service_minutes"])
        active = conn.execute(
            "SELECT started_at FROM service_records WHERE counter_id = ? AND ended_at IS NULL "
            "ORDER BY id DESC LIMIT 1", (c["id"],)).fetchone()
        free_in = 0.0
        if active:
            elapsed = (now - _parse(active["started_at"])).total_seconds() / 60
            free_in = max(0.0, avg - elapsed)
        heapq.heappush(slots, (free_in, c["id"], avg))

    waiting = conn.execute(
        f"SELECT * FROM customers WHERE queue_id = ? AND status = 'WAITING' {ORDER_SQL}", (queue_id,)).fetchall()

    def assign() -> Optional[float]:
        if not slots:
            return None
        free_in, cid, avg = heapq.heappop(slots)
        heapq.heappush(slots, (free_in + avg, cid, avg))
        return round(free_in, 1)

    entries = []
    for index, cust in enumerate(waiting):
        entries.append({"row": cust, "position": index + 1, "customers_ahead": index,
                        "estimated_wait_minutes": assign()})
    # What a brand-new NORMAL customer would face right now (they go to the back).
    new_customer_wait = assign()
    return {"entries": entries, "active_counters": len(counters), "new_customer_wait": new_customer_wait}


# --------------------------------------------------------------------------- tokens
def _token_dict(conn, row, estimate: Optional[dict] = None) -> dict:
    queue = get_queue_row(conn, row["queue_id"])
    counter_name = None
    if row["counter_id"]:
        counter_name = get_counter_row(conn, row["counter_id"])["name"]
    out = {
        "token": row["token"], "queue_id": row["queue_id"], "queue_name": queue["name"],
        "status": row["status"], "priority": INT_TO_PRIORITY[row["priority"]],
        "customer_name": row["customer_name"], "counter_id": row["counter_id"],
        "counter_name": counter_name, "created_at": row["created_at"],
        "called_at": row["called_at"], "finished_at": row["finished_at"],
        "position": None, "customers_ahead": None, "estimated_wait_minutes": None,
    }
    if row["status"] == "WAITING":
        if estimate is None:
            estimate = compute_queue_estimates(conn, row["queue_id"])
        for e in estimate["entries"]:
            if e["row"]["id"] == row["id"]:
                out.update(position=e["position"], customers_ahead=e["customers_ahead"],
                           estimated_wait_minutes=e["estimated_wait_minutes"])
    return out


def get_customer_row(conn, token: str):
    row = conn.execute("SELECT * FROM customers WHERE token = ?", (token.strip().upper(),)).fetchone()
    if not row:
        raise NotFound(f"Token {token.upper()} not found")
    return row


def token_details(conn, token: str) -> dict:
    return _token_dict(conn, get_customer_row(conn, token))


def _next_order_key(conn) -> int:
    return conn.execute("SELECT COALESCE(MAX(order_key), 0) + 1 FROM customers").fetchone()[0]


def generate_token(conn, queue_id: int, priority: Priority, customer_name: Optional[str]) -> dict:
    queue = get_queue_row(conn, queue_id)
    number = queue["last_number"] + 1           # safe: we hold the write lock
    conn.execute("UPDATE queues SET last_number = ? WHERE id = ?", (number, queue_id))
    token = f"{queue['prefix']}{number:03d}"
    name = customer_name.strip() if customer_name and customer_name.strip() else None
    conn.execute(
        "INSERT INTO customers (token, queue_id, customer_name, priority, status, order_key, created_at) "
        "VALUES (?, ?, ?, ?, 'WAITING', ?, ?)",
        (token, queue_id, name, PRIORITY_TO_INT[Priority(priority).value], _next_order_key(conn), _iso(utcnow())))
    return token_details(conn, token)


def call_next(conn, counter_id: int) -> dict:
    counter = get_counter_row(conn, counter_id)
    if not counter["is_active"]:
        raise Conflict("Counter is not active")
    busy = conn.execute(
        "SELECT token FROM customers WHERE counter_id = ? AND status = 'PROCESSING'", (counter_id,)).fetchone()
    if busy:
        raise Conflict(f"Counter is already serving {busy['token']}. Finish that customer first.")

    queue_ids = counter_queue_ids(conn, counter_id)
    marks = ",".join("?" * len(queue_ids))
    cust = conn.execute(
        f"SELECT * FROM customers WHERE status = 'WAITING' AND queue_id IN ({marks}) {ORDER_SQL} LIMIT 1",
        queue_ids).fetchone()
    if not cust:
        raise NotFound("No customers are waiting for this counter")

    started = _iso(utcnow())
    updated = conn.execute(
        "UPDATE customers SET status = 'PROCESSING', counter_id = ?, called_at = ?, finished_at = NULL "
        "WHERE id = ? AND status = 'WAITING'", (counter_id, started, cust["id"]))
    if updated.rowcount != 1:                    # defensive: someone else claimed it
        raise Conflict("Customer was already called by another counter")
    conn.execute(
        "INSERT INTO service_records (customer_id, counter_id, queue_id, started_at) VALUES (?,?,?,?)",
        (cust["id"], counter_id, cust["queue_id"], started))
    return token_details(conn, cust["token"])


def update_status(conn, token: str, new_status: str) -> dict:
    cust = get_customer_row(conn, token)
    current = cust["status"]

    if current in TERMINAL:
        raise Conflict(f"Token {cust['token']} is already {current}; it cannot be processed again")
    if current == "WAITING" and new_status != "CANCELLED":
        raise Conflict("A WAITING customer can only be CANCELLED. Call them from a counter first "
                       "to mark them SERVED or SKIPPED.")

    finished = _iso(utcnow())
    updated = conn.execute(
        "UPDATE customers SET status = ?, finished_at = ? WHERE id = ? AND status = ?",
        (new_status, finished, cust["id"], current))
    if updated.rowcount != 1:
        raise Conflict("Token was changed by another request. Please refresh and try again.")
    if current == "PROCESSING":
        conn.execute("UPDATE service_records SET ended_at = ?, outcome = ? "
                     "WHERE customer_id = ? AND ended_at IS NULL", (finished, new_status, cust["id"]))
    return token_details(conn, cust["token"])


def requeue(conn, token: str) -> dict:
    """Give a SKIPPED customer another chance: back of the line (within their priority level)."""
    cust = get_customer_row(conn, token)
    if cust["status"] != "SKIPPED":
        raise Conflict("Only a SKIPPED token can be put back in the queue")
    conn.execute(
        "UPDATE customers SET status = 'WAITING', order_key = ?, counter_id = NULL, "
        "called_at = NULL, finished_at = NULL WHERE id = ? AND status = 'SKIPPED'",
        (_next_order_key(conn), cust["id"]))
    return token_details(conn, cust["token"])


# --------------------------------------------------------------------------- queue status
def queue_status(conn, queue_id: int) -> dict:
    queue = get_queue_row(conn, queue_id)
    est = compute_queue_estimates(conn, queue_id)

    counts = {s: 0 for s in ("WAITING", "PROCESSING", "SERVED", "SKIPPED", "CANCELLED")}
    for r in conn.execute("SELECT status, COUNT(*) n FROM customers WHERE queue_id = ? GROUP BY status", (queue_id,)):
        counts[r["status"]] = r["n"]

    serving = conn.execute(
        "SELECT c.token, c.priority, c.called_at, c.counter_id, k.name AS counter_name "
        "FROM customers c JOIN counters k ON k.id = c.counter_id "
        "WHERE c.queue_id = ? AND c.status = 'PROCESSING' ORDER BY c.called_at", (queue_id,)).fetchall()

    return {
        "queue": _queue_dict(queue),
        "counts": counts,
        "active_counters": est["active_counters"],
        "new_customer_wait_minutes": est["new_customer_wait"],
        "now_serving": [{"token": s["token"], "priority": INT_TO_PRIORITY[s["priority"]],
                         "counter_id": s["counter_id"], "counter_name": s["counter_name"],
                         "called_at": s["called_at"]} for s in serving],
        "waiting": [{"token": e["row"]["token"], "priority": INT_TO_PRIORITY[e["row"]["priority"]],
                     "position": e["position"], "customers_ahead": e["customers_ahead"],
                     "estimated_wait_minutes": e["estimated_wait_minutes"]} for e in est["entries"]],
        "generated_at": _iso(utcnow()),
    }
