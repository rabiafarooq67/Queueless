from fastapi import APIRouter, BackgroundTasks

from .. import services
from ..database import db
from ..realtime import manager
from ..schemas import QueueCreate, QueueOut, QueueUpdate

router = APIRouter(prefix="/queues", tags=["Queues"])


@router.post("", status_code=201, response_model=QueueOut, summary="Create a service queue")
def create_queue(body: QueueCreate):
    with db(write=True) as conn:
        return services.create_queue(conn, body.name, body.prefix, body.default_service_minutes)


@router.get("", response_model=list[QueueOut], summary="List all queues")
def list_queues():
    with db() as conn:
        return services.list_queues(conn)


@router.get("/{queue_id}", response_model=QueueOut, summary="Get one queue")
def get_queue(queue_id: int):
    with db() as conn:
        return services.get_queue(conn, queue_id)


@router.patch("/{queue_id}", response_model=QueueOut, summary="Change a queue's default service time")
def update_queue(queue_id: int, body: QueueUpdate, background: BackgroundTasks):
    with db(write=True) as conn:
        result = services.update_queue(conn, queue_id, body.default_service_minutes)
    background.add_task(manager.broadcast, queue_id)
    return result


@router.get("/{queue_id}/status", summary="Live queue status",
            description="Counts per status, who is being served and where, the waiting list with "
                        "positions and estimated waits, and the wait a new customer would face.")
def queue_status(queue_id: int):
    with db() as conn:
        return services.queue_status(conn, queue_id)
