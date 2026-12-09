from tests.conftest import make_counter, make_queue, make_token


def test_emergency_jumps_ahead_of_normal(client):
    q = make_queue(client)
    c = make_counter(client, [q])
    make_token(client, q)                        # C001 normal
    make_token(client, q)                        # C002 normal
    e = make_token(client, q, "EMERGENCY")       # C003 emergency
    assert e["position"] == 1 and e["customers_ahead"] == 0
    assert client.get("/tokens/C001").json()["position"] == 2       # positions recalculated
    assert client.post(f"/counters/{c}/next").json()["token"] == "C003"


def test_priority_order_emergency_special_normal_then_fifo(client):
    q = make_queue(client)
    c = make_counter(client, [q])
    make_token(client, q, "NORMAL")              # C001
    make_token(client, q, "SPECIAL")             # C002
    make_token(client, q, "EMERGENCY")           # C003
    make_token(client, q, "SPECIAL")             # C004
    order = []
    for _ in range(4):
        order.append(client.post(f"/counters/{c}/next").json()["token"])
        client.patch(f"/tokens/{order[-1]}/status", json={"status": "SERVED"})
    assert order == ["C003", "C002", "C004", "C001"]


def test_priority_is_validated(client):
    q = make_queue(client)
    assert client.post(f"/queues/{q}/tokens", json={"priority": "URGENT"}).status_code == 422
