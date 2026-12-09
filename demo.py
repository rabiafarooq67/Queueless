"""Fills a running server with demo data and walks one customer through the system.

    uvicorn app.main:app          (terminal 1)
    python scripts/demo.py        (terminal 2)
"""
import json
import urllib.request

BASE = "http://127.0.0.1:8000"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())


q = call("POST", "/queues", {"name": "Demo OPD", "prefix": "D", "default_service_minutes": 6})["id"]
c1 = call("POST", "/counters", {"name": "Demo Counter 1", "queue_ids": [q]})["id"]
c2 = call("POST", "/counters", {"name": "Demo Counter 2", "queue_ids": [q]})["id"]
print("queue", q, "counters", c1, c2)

for name, prio in [("Ali", "NORMAL"), ("Sara", "NORMAL"), ("Bilal", "NORMAL"), ("Hina", "EMERGENCY")]:
    t = call("POST", f"/queues/{q}/tokens", {"customer_name": name, "priority": prio})
    print(f"{t['token']} {name:6} {prio:9} position={t['position']} wait={t['estimated_wait_minutes']} min")

first = call("POST", f"/counters/{c1}/next")
print("counter 1 called:", first["token"], "(emergency goes first)")
print("served:", call("PATCH", f"/tokens/{first['token']}/status", {"status": "SERVED"})["status"])
print(json.dumps(call("GET", f"/queues/{q}/status"), indent=2))
