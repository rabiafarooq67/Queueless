from concurrent.futures import ThreadPoolExecutor

from app import services
from app.database import db
from tests.conftest import make_counter, make_queue, make_token


def test_create_multiple_queues_and_reject_duplicates(client):
    make_queue(client, "Cardiology", "C")
    make_queue(client, "Pharmacy", "P")
    assert len(client.get("/queues").json()) == 2
    dup = client.post("/queues", json={"name": "Other", "prefix": "c"})   # prefix clash (case-insensitive)
    assert dup.status_code == 409


def test_queue_validation(client):
    assert client.post("/queues", json={"name": "X", "prefix": "12"}).status_code == 422
    assert client.post("/queues", json={"name": "X", "prefix": "X", "default_service_minutes": 0}).status_code == 422


def test_tokens_are_unique_and_sequential_per_queue(client):
    c = make_queue(client, "Cardiology", "C")
    p = make_queue(client, "Pharmacy", "P")
    tokens = [make_token(client, c)["token"] for _ in range(3)] + [make_token(client, p)["token"]]
    assert tokens == ["C001", "C002", "C003", "P001"]
    assert len(set(tokens)) == len(tokens)


def test_token_details_and_404(client):
    q = make_queue(client)
    make_token(client, q, name="Ayesha")
    body = client.get("/tokens/c001").json()          # lookup is case-insensitive
    assert body["token"] == "C001" and body["customer_name"] == "Ayesha"
    assert body["status"] == "WAITING" and body["position"] == 1
    assert client.get("/tokens/NOPE").status_code == 404
    assert client.post("/queues/999/tokens").status_code == 404


def test_token_body_is_optional(client):
    q = make_queue(client)
    r = client.post(f"/queues/{q}/tokens")
    assert r.status_code == 201 and r.json()["priority"] == "NORMAL"


def test_concurrent_token_generation_never_duplicates(client):
    qid = make_queue(client)

    def grab(_):
        with db(write=True) as conn:
            return services.generate_token(conn, qid, "NORMAL", None)["token"]

    with ThreadPoolExecutor(max_workers=12) as pool:
        tokens = list(pool.map(grab, range(40)))
    assert len(set(tokens)) == 40
