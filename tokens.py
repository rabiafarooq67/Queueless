from typing import Optional

from fastapi import APIRouter, BackgroundTasks

from .. import services
from ..database import db
from ..realtime import manager
from ..schemas import StatusUpdate, TokenCreate, TokenOut

router = APIRouter(tags=["Tokens"])


def _queues_touched(conn, token_info: dict) -> list[int]:
    """Queues whose positions/estimates may change: the token's queue plus every queue
    served by the counter that just became free."""
    ids = {token_info["queue_id"]}
    if token_info["counter_id"]:
        ids.update(services.counter_queue_ids(conn, token_info["counter_id"]))
    return sorted(ids)


@router.post("/queues/{queue_id}/tokens", status_code=201, response_model=TokenOut,
             summary="Generate a unique token for a customer")
def create_token(queue_id: int, background: BackgroundTasks, body: Optional[TokenCreate] = None):
    body = body or TokenCreate()
    with db(write=True) as conn:
        result = services.generate_token(conn, queue_id, body.priority, body.customer_name)
    background.add_task(manager.broadcast, queue_id)
    return result


@router.get("/tokens/{token}", response_model=TokenOut, summary="Token details, position and wait estimate")
def get_token(token: str):
    with db() as conn:
        return services.token_details(conn, token)


@router.patch("/tokens/{token}/status", response_model=TokenOut,
              summary="Mark a token SERVED, SKIPPED or CANCELLED",
              description="PROCESSING -> SERVED | SKIPPED | CANCELLED.  WAITING -> CANCELLED only.  "
                          "Finished tokens are locked (409), which prevents duplicate processing.")
def update_status(token: str, body: StatusUpdate, background: BackgroundTasks):
    with db(write=True) as conn:
        result = services.update_status(conn, token, body.status.value)
        queue_ids = _queues_touched(conn, result)
    background.add_task(manager.broadcast_many, queue_ids)
    return result


@router.post("/tokens/{token}/requeue", response_model=TokenOut,
             summary="Put a SKIPPED customer back at the end of the line")
def requeue(token: str, background: BackgroundTasks):
    with db(write=True) as conn:
        result = services.requeue(conn, token)
    background.add_task(manager.broadcast, result["queue_id"])
    return result
