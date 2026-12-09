# QueueLess - Digital Queue Management Backend

Python 3.9+ - FastAPI - SQLite. Manages multiple service queues, issues unique tokens, drives multiple
counters, estimates waiting times and pushes live updates.

## Requirements coverage

| Requirement | How it is met |
|---|---|
| Queue creation, unique tokens | `POST /queues`, `POST /queues/{id}/tokens` (`C001`, `C002`, ...; `UNIQUE` in DB, atomic numbering) |
| Counter management | `POST /counters` (a counter can serve several queues), `POST /counters/{id}/next` |
| Served / skipped / cancelled, no duplicate processing | `PATCH /tokens/{t}/status`; finished tokens are locked (409); DB enforces one customer per counter |
| Waiting-time estimate | customers ahead + average service time **per counter**, learned from real history |
| Dynamic updates | positions/waits derived on every read **and** pushed on every change |
| Persistence + APIs | SQLite file `queueless.db`; `GET /queues/{id}/status`, `GET /tokens/{t}` |
| **Real-time updates** (bonus) | WebSocket `/ws/queues/{id}`, `/ws/tokens/{token}` |
| **Priority queues** (bonus) | `priority`: `NORMAL`, `SPECIAL`, `EMERGENCY` |
| **Swagger / Postman** (bonus) | `/docs`, `/redoc`, `docs/postman_collection.json`, `docs/openapi.json` |
| **Tests + design docs** (bonus) | 33 pytest tests; `docs/ARCHITECTURE.md`, `docs/schema.sql` |

## Setup

```bash
python -m venv venv
venv\Scripts\activate              # Windows      (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open **http://127.0.0.1:8000/docs** (Swagger UI). The database is created automatically on first start.
Set `QUEUELESS_DB=/path/to/file.db` to store it elsewhere.

### Try it quickly

```bash
python scripts/demo.py             # creates demo data and walks through the flow
python scripts/ws_listen.py 1      # in another terminal: watch queue 1 update live
```

### Run the tests

```bash
pip install -r requirements-dev.txt
pytest -v
```

### Postman

Import `docs/postman_collection.json`, then run the three folders in order. Ids and tokens are saved into
collection variables automatically. For live updates create a WebSocket request to
`ws://127.0.0.1:8000/ws/queues/1`.

## Typical flow

1. `POST /queues` `{"name":"Cardiology OPD","prefix":"C","default_service_minutes":10}`
2. `POST /counters` `{"name":"Counter 1","queue_ids":[1]}`
3. `POST /queues/1/tokens` `{"priority":"NORMAL","customer_name":"Ali"}` -> `C001`, position, estimated wait
4. `POST /counters/1/next` -> calls the next eligible customer (emergency first, then special, then FIFO)
5. `PATCH /tokens/C001/status` `{"status":"SERVED"}` (or `SKIPPED` / `CANCELLED`)
6. `POST /tokens/C001/requeue` brings a SKIPPED customer back to the end of the line

## Project layout

```
app/
  main.py          FastAPI app, error mapping
  database.py      schema + atomic transactions
  services.py      business logic + waiting-time estimation
  schemas.py       request/response models
  realtime.py      WebSocket manager
  routers/         queues.py, counters.py, tokens.py
tests/             33 tests (API, priority, estimation, concurrency, WebSocket)
docs/              ARCHITECTURE.md, schema.sql, openapi.json, postman_collection.json
scripts/           demo.py, ws_listen.py, generate_docs.py
```

See `docs/ARCHITECTURE.md` for design decisions and known limitations.
