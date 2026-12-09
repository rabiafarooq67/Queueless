# QueueLess - Architecture & Design

## 1. Layers

```mermaid
flowchart LR
    C[Clients<br/>kiosk / counter screen / mobile / Postman] -->|REST| R[Routers<br/>app/routers/*]
    C <-->|WebSocket| W[realtime.py<br/>ConnectionManager]
    R --> S[services.py<br/>business rules + estimation]
    R -->|after each change| W
    W --> S
    S --> D[(SQLite<br/>queueless.db)]
```

| Layer | File(s) | Responsibility |
|---|---|---|
| API | `app/routers/queues.py`, `counters.py`, `tokens.py` | HTTP, validation (Pydantic), choosing read vs. write transaction |
| Real-time | `app/realtime.py` | WebSocket subscriptions; re-sends a fresh snapshot after every change |
| Domain | `app/services.py` | All rules: token numbering, calling next, status transitions, waiting-time simulation |
| Data | `app/database.py` | Schema, connection handling, atomic write transactions |

Routers never contain business rules and services never know about HTTP (they raise `NotFound`/`Conflict`, `main.py` maps them to 404/409).

## 2. Database schema

```mermaid
erDiagram
    QUEUES ||--o{ CUSTOMERS : "has tokens"
    QUEUES ||--o{ COUNTER_QUEUES : "served via"
    COUNTERS ||--o{ COUNTER_QUEUES : "eligible for"
    COUNTERS ||--o{ CUSTOMERS : "currently serves"
    CUSTOMERS ||--o{ SERVICE_RECORDS : "service history"
    COUNTERS ||--o{ SERVICE_RECORDS : "performed"
    QUEUES {
        int id PK
        text name UK
        text prefix UK
        real default_service_minutes
        int last_number
    }
    COUNTERS {
        int id PK
        text name UK
        int is_active
    }
    COUNTER_QUEUES {
        int counter_id PK
        int queue_id PK
    }
    CUSTOMERS {
        int id PK
        text token UK
        int queue_id FK
        int priority "0 normal, 1 special, 2 emergency"
        text status
        int order_key "FIFO tie-breaker"
        int counter_id FK
    }
    SERVICE_RECORDS {
        int id PK
        int customer_id FK
        int counter_id FK
        int queue_id FK
        text started_at
        text ended_at
        text outcome
    }
```
Full DDL: [`schema.sql`](schema.sql).

**Integrity guarantees enforced by the database itself**

* `customers.token` is `UNIQUE` -> a duplicate token is impossible.
* Partial unique index `ON customers(counter_id) WHERE status='PROCESSING'` -> a counter can never be serving two customers.
* `CHECK` constraints on status and priority; foreign keys are on.

## 3. Customer lifecycle

```mermaid
stateDiagram-v2
    [*] --> WAITING: POST /queues/{id}/tokens
    WAITING --> PROCESSING: counter calls next
    WAITING --> CANCELLED: customer leaves
    PROCESSING --> SERVED
    PROCESSING --> SKIPPED: no-show
    PROCESSING --> CANCELLED
    SKIPPED --> WAITING: POST /tokens/{t}/requeue (back of line)
    SERVED --> [*]
    CANCELLED --> [*]
```
`SERVED` and `CANCELLED` are final. Any further change returns **409**, which is how duplicate processing is prevented. Every transition is also a conditional `UPDATE ... WHERE status = <expected>` and the rowcount is checked.

## 4. Who is called next?

A counter may serve one or more queues (`counter_queues`). "Next eligible customer" =

```
WAITING customers in the counter's queues
ORDER BY priority DESC (EMERGENCY > SPECIAL > NORMAL), order_key ASC (first come, first served)
LIMIT 1
```
Because an emergency token jumps ahead of everyone of lower priority, the positions of all those customers are recalculated automatically (see 6).

## 5. Waiting-time estimation

For a WAITING customer: *customers ahead* = their rank in the ordering above minus 1.

The estimate is a small simulation (`compute_queue_estimates`):

1. Each **active** counter eligible for the queue is a *slot*.
2. A slot is free in `max(0, avg - elapsed)` minutes if it is serving someone now, otherwise 0.
3. Walk the waiting list in order. Each customer takes the slot that frees up first; their wait = that moment. The slot then stays busy for **that counter's** average.

`avg` is the counter's own mean over its last 20 **SERVED** services in that queue once it has at least 3; before that, the queue's `default_service_minutes` is used. Skipped/cancelled services are ignored so they cannot distort it.

Example - default 10 min, two idle counters, four waiting: waits are `0, 0, 10, 10`. Close one counter: `0, 10, 20, 30`.

If no active counter serves the queue the estimate is `null` (position is still shown).

## 6. Dynamic updates

Positions and waits are **derived on every read**, never stored, so they cannot go stale. After each mutation the API also pushes a fresh snapshot over WebSocket to every subscriber of the affected queues (the token's queue and every queue served by the counter involved).

| Event | Recalculated for |
|---|---|
| Token created / cancelled / requeued | that queue |
| Counter calls next / finishes a customer | all queues that counter serves |
| Counter opened / closed / created | all queues that counter serves |
| Queue default service time changed | that queue |

WebSocket messages: `{"event": "queue_update", "data": <GET /queues/{id}/status>}` and `{"event": "token_update", "data": <GET /tokens/{t}>}`.

## 7. Concurrency

Every write runs in `BEGIN IMMEDIATE`, which takes SQLite's write lock before reading. So "find the next customer, then claim it" and "read last_number, then increment" are atomic; concurrent requests queue up instead of colliding. This is covered by tests that fire 40 parallel token requests and 6 counters calling simultaneously.

## 8. API summary

| Method | Path | Purpose |
|---|---|---|
| POST / GET | `/queues` | create / list queues |
| GET / PATCH | `/queues/{id}` | read / change default service time |
| GET | `/queues/{id}/status` | live queue status |
| POST / GET | `/counters` | create / list counters |
| GET | `/counters/{id}` | counter + current token |
| PATCH | `/counters/{id}/availability` | open / close counter |
| POST | `/counters/{id}/next` | call next eligible customer |
| POST | `/queues/{id}/tokens` | generate token (optional priority, name) |
| GET | `/tokens/{token}` | token details, position, wait |
| PATCH | `/tokens/{token}/status` | SERVED / SKIPPED / CANCELLED |
| POST | `/tokens/{token}/requeue` | SKIPPED -> WAITING |
| WS | `/ws/queues/{id}`, `/ws/tokens/{token}` | live updates |

Interactive docs: `/docs` (Swagger UI) and `/redoc`; machine-readable: `docs/openapi.json`; Postman: `docs/postman_collection.json`.

## 9. Assumptions and limitations (honest list)

* **SQLite + a single server process.** WebSocket subscriptions live in memory, so running several worker processes would need Redis pub/sub (or similar) and a move to PostgreSQL.
* **Estimates are statistical**, not promises. A counter shared between several queues is treated as available to each queue independently.
* **Strict priority** can starve NORMAL customers if emergencies arrive continuously. That is deliberate for hospital use; an "aging" rule could be added.
* **No authentication.** Any client can call counter endpoints. In production add roles (customer / counter staff / admin).
* Token numbers keep increasing and are not reset each day.
