import pytest
from starlette.websockets import WebSocketDisconnect

from tests.conftest import make_counter, make_queue, make_token


def test_queue_websocket_pushes_every_change(client):
    q = make_queue(client)
    c = make_counter(client, [q])
    with client.websocket_connect(f"/ws/queues/{q}") as ws:
        first = ws.receive_json()
        assert first["event"] == "queue_update" and first["data"]["counts"]["WAITING"] == 0

        make_token(client, q)
        assert ws.receive_json()["data"]["counts"]["WAITING"] == 1

        client.post(f"/counters/{c}/next")
        update = ws.receive_json()["data"]
        assert update["counts"]["PROCESSING"] == 1 and update["now_serving"][0]["token"] == "C001"

        client.patch("/tokens/C001/status", json={"status": "SERVED"})
        assert ws.receive_json()["data"]["counts"]["SERVED"] == 1


def test_token_websocket_follows_one_customer(client):
    q = make_queue(client, minutes=10)
    c = make_counter(client, [q])
    make_token(client, q)
    make_token(client, q)
    with client.websocket_connect("/ws/tokens/C002") as ws:
        assert ws.receive_json()["data"]["position"] == 2
        client.post(f"/counters/{c}/next")                       # C001 is called -> C002 moves up
        data = ws.receive_json()["data"]
        assert data["position"] == 1 and data["status"] == "WAITING"
        client.patch("/tokens/C001/status", json={"status": "SERVED"})
        client.post(f"/counters/{c}/next")
        assert ws.receive_json()["data"]["position"] == 1          # counter freed: estimate refreshed
        assert ws.receive_json()["data"]["status"] == "PROCESSING"


def test_websocket_unknown_queue_or_token_is_rejected(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/queues/999"):
            pass
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/tokens/NOPE"):
            pass
