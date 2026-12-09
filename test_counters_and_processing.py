from concurrent.futures import ThreadPoolExecutor

from app import services
from app.database import db
from tests.conftest import make_counter, make_queue, make_token


def test_counter_calls_customers_in_fifo_order(client):
    q = make_queue(client)
    c = make_counter(client, [q])
    for _ in range(3):
        make_token(client, q)
    assert client.post(f"/counters/{c}/next").json()["token"] == "C001"
    client.patch("/tokens/C001/status", json={"status": "SERVED"})
    assert client.post(f"/counters/{c}/next").json()["token"] == "C002"


def test_counter_cannot_call_next_while_busy(client):
    q = make_queue(client)
    c = make_counter(client, [q])
    make_token(client, q)
    make_token(client, q)
    client.post(f"/counters/{c}/next")
    r = client.post(f"/counters/{c}/next")
    assert r.status_code == 409 and "C001" in r.json()["detail"]


def test_no_waiting_customers_returns_404(client):
    q = make_queue(client)
    c = make_counter(client, [q])
    assert client.post(f"/counters/{c}/next").status_code == 404


def test_served_skipped_cancelled_flow(client):
    q = make_queue(client)
    c = make_counter(client, [q], "A")
    d = make_counter(client, [q], "B")
    for _ in range(3):
        make_token(client, q)
    client.post(f"/counters/{c}/next")                   # C001 -> counter A
    client.post(f"/counters/{d}/next")                   # C002 -> counter B
    assert client.patch("/tokens/C001/status", json={"status": "SERVED"}).json()["status"] == "SERVED"
    assert client.patch("/tokens/C002/status", json={"status": "SKIPPED"}).json()["status"] == "SKIPPED"
    assert client.patch("/tokens/C003/status", json={"status": "CANCELLED"}).json()["status"] == "CANCELLED"
    counts = client.get(f"/queues/{q}/status").json()["counts"]
    assert counts == {"WAITING": 0, "PROCESSING": 0, "SERVED": 1, "SKIPPED": 1, "CANCELLED": 1}


def test_duplicate_processing_is_blocked(client):
    q = make_queue(client)
    c = make_counter(client, [q])
    make_token(client, q)
    client.post(f"/counters/{c}/next")
    assert client.patch("/tokens/C001/status", json={"status": "SERVED"}).status_code == 200
    again = client.patch("/tokens/C001/status", json={"status": "SERVED"})
    assert again.status_code == 409
    other = client.patch("/tokens/C001/status", json={"status": "CANCELLED"})
    assert other.status_code == 409


def test_waiting_customer_can_only_be_cancelled(client):
    q = make_queue(client)
    make_token(client, q)
    assert client.patch("/tokens/C001/status", json={"status": "SERVED"}).status_code == 409
    assert client.patch("/tokens/C001/status", json={"status": "CANCELLED"}).status_code == 200
    assert client.patch("/tokens/C001/status", json={"status": "BOGUS"}).status_code == 422


def test_cancelled_customer_is_never_called(client):
    q = make_queue(client)
    c = make_counter(client, [q])
    make_token(client, q)
    make_token(client, q)
    client.patch("/tokens/C001/status", json={"status": "CANCELLED"})
    assert client.post(f"/counters/{c}/next").json()["token"] == "C002"


def test_requeue_skipped_customer_goes_to_back(client):
    q = make_queue(client)
    c = make_counter(client, [q])
    make_token(client, q)
    make_token(client, q)
    client.post(f"/counters/{c}/next")
    client.patch("/tokens/C001/status", json={"status": "SKIPPED"})
    assert client.post("/tokens/C002/requeue").status_code == 409        # not skipped
    back = client.post("/tokens/C001/requeue").json()
    assert back["status"] == "WAITING" and back["position"] == 2         # behind C002
    assert client.post(f"/counters/{c}/next").json()["token"] == "C002"


def test_inactive_counter_cannot_call_and_busy_counter_cannot_close(client):
    q = make_queue(client)
    c = make_counter(client, [q])
    make_token(client, q)
    client.patch(f"/counters/{c}/availability", json={"active": False})
    assert client.post(f"/counters/{c}/next").status_code == 409
    client.patch(f"/counters/{c}/availability", json={"active": True})
    client.post(f"/counters/{c}/next")
    assert client.patch(f"/counters/{c}/availability", json={"active": False}).status_code == 409
    assert client.get(f"/counters/{c}").json()["current_token"] == "C001"


def test_counter_only_serves_its_eligible_queues(client):
    a = make_queue(client, "A", "A")
    b = make_queue(client, "B", "B")
    ca = make_counter(client, [a], "only-A")
    make_token(client, b)
    assert client.post(f"/counters/{ca}/next").status_code == 404        # B001 is not eligible


def test_counter_serving_two_queues_takes_oldest_first(client):
    a = make_queue(client, "A", "A")
    b = make_queue(client, "B", "B")
    c = make_counter(client, [a, b])
    make_token(client, b)        # B001 arrives first
    make_token(client, a)        # A001 second
    assert client.post(f"/counters/{c}/next").json()["token"] == "B001"
    client.patch("/tokens/B001/status", json={"status": "SERVED"})
    assert client.post(f"/counters/{c}/next").json()["token"] == "A001"


def test_counter_validation(client):
    assert client.post("/counters", json={"name": "X", "queue_ids": []}).status_code == 422
    assert client.post("/counters", json={"name": "X", "queue_ids": [99]}).status_code == 404
    q = make_queue(client)
    make_counter(client, [q], "Same")
    assert client.post("/counters", json={"name": "Same", "queue_ids": [q]}).status_code == 409


def test_two_counters_never_get_the_same_customer(client):
    q = make_queue(client)
    counters = [make_counter(client, [q], f"C{i}") for i in range(6)]
    for _ in range(6):
        make_token(client, q)

    def call(cid):
        with db(write=True) as conn:
            return services.call_next(conn, cid)["token"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        called = list(pool.map(call, counters))
    assert sorted(called) == [f"C00{i}" for i in range(1, 7)]
