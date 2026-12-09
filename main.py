from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import realtime
from .database import init_db
from .errors import AppError
from .routers import counters, queues, tokens

DESCRIPTION = """
**QueueLess** replaces paper queues in hospitals, banks and universities.

Typical flow: create queues -> create counters -> customers take tokens -> counters call next ->
mark SERVED / SKIPPED / CANCELLED. Positions and waiting times are recalculated on every change
and pushed live over WebSocket (`/ws/queues/{id}`, `/ws/tokens/{token}`).
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="QueueLess API", version="2.0.0", description=DESCRIPTION, lifespan=lifespan)


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


app.include_router(queues.router)
app.include_router(counters.router)
app.include_router(tokens.router)
app.include_router(realtime.router)


@app.get("/", tags=["System"], summary="API index")
def home():
    return {"service": "QueueLess", "docs": "/docs", "openapi": "/openapi.json",
            "websockets": ["/ws/queues/{queue_id}", "/ws/tokens/{token}"]}


@app.get("/health", tags=["System"], summary="Health check")
def health():
    return {"status": "ok"}
