"""Waiting-time estimation. Time is frozen/controlled so every number is exact."""
from datetime import datetime, timedelta, timezone

import pytest

from app import services
from tests.conftest import make_counter, make_queue, make_token

T0 = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def clock(monkeypatch):
    state = {"now": T0}
    monkeypatch.setattr(services, "utcnow", lambda: state["now"])

    def advance(minutes):
        state["now"] = state["now"] + timedelta(minutes=minutes)
    return advance


def waits(client, queue_id):
    return [w["estimated_wait_minutes"] for w in client.get(f"/queues/{queue_id}/status").json()["waiting"]]


def test_single_counter_waits_grow_by_average_service_time(client, clock):
    q = make_queue(client, minutes=10)
    make_counter(client, [q])
    for _ in range(3):
        make_token(client, q)
    assert waits(client, q) == [0.0, 10.0, 20.0]
    assert client.get(f"/queues/{q}/status").json()["new_customer_wait_minutes"] == 30.0


def test_more_counters_means_shorter_waits(client, clock):
    q = make_queue(client, minutes=10)
    make_counter(client, [q], "A")
    make_counter(client, [q], "B")
    for _ in range(4):
        make_token(client, q)
    assert waits(client, q) == [0.0, 0.0, 10.0, 10.0]


def test_remaining_time_of_customer_being_served_is_used(client, clock):
    q = make_queue(client, minutes=10)
    c = make_counter(client, [q])
    for _ in range(3):
        make_token(client, q)
    client.post(f"/counters/{c}/next")           # C001 starts at 09:00
    clock(4)                                     # 4 minutes later
    assert waits(client, q) == [6.0, 16.0]       # 10-4 left, then +10
    clock(20)                                    # overran the average -> never negative
    assert waits(client, q) == [0.0, 10.0]


def test_no_active_counter_gives_null_estimate(client, clock):
    q = make_queue(client)
    c = make_counter(client, [q])
    make_token(client, q)
    client.patch(f"/counters/{c}/availability", json={"active": False})
    body = client.get("/tokens/C001").json()
    assert body["estimated_wait_minutes"] is None and body["position"] == 1
    assert client.get(f"/queues/{q}/status").json()["active_counters"] == 0


def test_estimates_recalculate_when_counter_state_changes(client, clock):
    q = make_queue(client, minutes=10)
    a = make_counter(client, [q], "A")
    b = make_counter(client, [q], "B")
    for _ in range(4):
        make_token(client, q)
    assert waits(client, q) == [0.0, 0.0, 10.0, 10.0]
    client.patch(f"/counters/{b}/availability", json={"active": False})
    assert waits(client, q) == [0.0, 10.0, 20.0, 30.0]
    client.patch(f"/counters/{b}/availability", json={"active": True})
    assert waits(client, q) == [0.0, 0.0, 10.0, 10.0]


def test_positions_recalculate_when_customers_leave(client, clock):
    q = make_queue(client, minutes=10)
    make_counter(client, [q])
    for _ in range(3):
        make_token(client, q)
    assert client.get("/tokens/C003").json()["position"] == 3
    client.patch("/tokens/C001/status", json={"status": "CANCELLED"})
    third = client.get("/tokens/C003").json()
    assert third["position"] == 2 and third["customers_ahead"] == 1 and third["estimated_wait_minutes"] == 10.0


def test_average_service_time_is_learned_per_counter(client, clock):
    q = make_queue(client, minutes=10)                    # default says 10 min
    c = make_counter(client, [q])
    for _ in range(3):                                    # 3 real services of exactly 2 minutes
        make_token(client, q)
        client.post(f"/counters/{c}/next")
        clock(2)
        client.patch(f"/tokens/{client.get(f'/counters/{c}').json()['current_token']}/status",
                     json={"status": "SERVED"})
    for _ in range(3):
        make_token(client, q)
    assert waits(client, q) == [0.0, 2.0, 4.0]            # learned 2 min, not the 10 min default


def test_skipped_services_do_not_distort_the_average(client, clock):
    q = make_queue(client, minutes=10)
    c = make_counter(client, [q])
    for _ in range(3):
        make_token(client, q)
        client.post(f"/counters/{c}/next")
        clock(1)
        client.patch(f"/tokens/{client.get(f'/counters/{c}').json()['current_token']}/status",
                     json={"status": "SKIPPED"})
    make_token(client, q)
    make_token(client, q)
    assert waits(client, q) == [0.0, 10.0]                # still using the default
