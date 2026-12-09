"""Regenerates docs/openapi.json, docs/schema.sql and docs/postman_collection.json.

Run from the project root:   python scripts/generate_docs.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.database import SCHEMA          # noqa: E402
from app.main import app                 # noqa: E402

DOCS = ROOT / "docs"
DOCS.mkdir(exist_ok=True)

(DOCS / "openapi.json").write_text(json.dumps(app.openapi(), indent=2))
(DOCS / "schema.sql").write_text("-- QueueLess SQLite schema (generated from app/database.py)\n" + SCHEMA)


def save_var(name, expr):
    return (f'pm.test("status is 2xx", () => pm.expect(pm.response.code).to.be.within(200, 299));\n'
            f'pm.collectionVariables.set("{name}", {expr});')


def req(name, method, path, body=None, test=None, desc=""):
    item = {"name": name, "request": {
        "method": method,
        "header": [{"key": "Content-Type", "value": "application/json"}] if body is not None else [],
        "url": {"raw": "{{base_url}}" + path, "host": ["{{base_url}}"], "path": path.strip("/").split("/")},
        "description": desc}}
    if body is not None:
        item["request"]["body"] = {"mode": "raw", "raw": json.dumps(body, indent=2),
                                   "options": {"raw": {"language": "json"}}}
    item["event"] = [{"listen": "test", "script": {"type": "text/javascript", "exec": (test or
        'pm.test("status is 2xx", () => pm.expect(pm.response.code).to.be.within(200, 299));').split("\n")}}]
    return item


folders = [
    ("1. Setup", [
        req("Create queue - Cardiology", "POST", "/queues",
            {"name": "Cardiology OPD", "prefix": "C", "default_service_minutes": 10},
            save_var("queue_id", "pm.response.json().id")),
        req("Create queue - Pharmacy", "POST", "/queues",
            {"name": "Pharmacy", "prefix": "P", "default_service_minutes": 3},
            save_var("queue2_id", "pm.response.json().id")),
        req("Create counter 1 (Cardiology)", "POST", "/counters",
            {"name": "Counter 1", "queue_ids": ["{{queue_id}}"]},
            save_var("counter_id", "pm.response.json().id")),
        req("Create counter 2 (Cardiology + Pharmacy)", "POST", "/counters",
            {"name": "Counter 2", "queue_ids": ["{{queue_id}}", "{{queue2_id}}"]},
            save_var("counter2_id", "pm.response.json().id")),
        req("List queues", "GET", "/queues"),
        req("List counters", "GET", "/counters"),
    ]),
    ("2. Customers", [
        req("Take token (normal)", "POST", "/queues/{{queue_id}}/tokens",
            {"priority": "NORMAL", "customer_name": "Ali"}, save_var("token", "pm.response.json().token")),
        req("Take token (EMERGENCY)", "POST", "/queues/{{queue_id}}/tokens",
            {"priority": "EMERGENCY", "customer_name": "Sara"}, save_var("token_emergency", "pm.response.json().token")),
        req("Token details + wait estimate", "GET", "/tokens/{{token}}"),
        req("Queue status", "GET", "/queues/{{queue_id}}/status"),
    ]),
    ("3. Counter workflow", [
        req("Counter 1 calls next", "POST", "/counters/{{counter_id}}/next", None,
            save_var("serving", "pm.response.json().token")),
        req("Mark SERVED", "PATCH", "/tokens/{{serving}}/status", {"status": "SERVED"}),
        req("Mark SKIPPED", "PATCH", "/tokens/{{serving}}/status", {"status": "SKIPPED"}),
        req("Mark CANCELLED", "PATCH", "/tokens/{{token}}/status", {"status": "CANCELLED"}),
        req("Requeue a SKIPPED token", "POST", "/tokens/{{serving}}/requeue"),
        req("Close counter 2 (lunch)", "PATCH", "/counters/{{counter2_id}}/availability", {"active": False}),
        req("Reopen counter 2", "PATCH", "/counters/{{counter2_id}}/availability", {"active": True}),
        req("Change default service time", "PATCH", "/queues/{{queue_id}}", {"default_service_minutes": 8}),
    ]),
]

collection = {
    "info": {"name": "QueueLess API", "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
             "description": "Run the folders top to bottom. IDs and tokens are stored in collection variables automatically. "
                            "Real-time: open a WebSocket request to {{ws_url}}/ws/queues/{{queue_id}}."},
    "variable": [{"key": "base_url", "value": "http://127.0.0.1:8000"},
                 {"key": "ws_url", "value": "ws://127.0.0.1:8000"}],
    "item": [{"name": n, "item": items} for n, items in folders],
}
(DOCS / "postman_collection.json").write_text(json.dumps(collection, indent=2))
print("generated: openapi.json, schema.sql, postman_collection.json")
