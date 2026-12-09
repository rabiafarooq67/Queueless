import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A fresh SQLite database for every test."""
    monkeypatch.setenv("QUEUELESS_DB", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


# ---- small helpers so tests read like stories ----
def make_queue(client, name="Cardiology", prefix="C", minutes=10):
    r = client.post("/queues", json={"name": name, "prefix": prefix, "default_service_minutes": minutes})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def make_counter(client, queue_ids, name="Counter 1"):
    r = client.post("/counters", json={"name": name, "queue_ids": queue_ids})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def make_token(client, queue_id, priority="NORMAL", name=None):
    r = client.post(f"/queues/{queue_id}/tokens", json={"priority": priority, "customer_name": name})
    assert r.status_code == 201, r.text
    return r.json()
