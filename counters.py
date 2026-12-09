from fastapi import APIRouter, BackgroundTasks

from .. import services
from ..database import db
from ..realtime import manager
from ..schemas import CounterAvailability, CounterCreate, CounterOut, TokenOut

router = APIRouter(prefix="/counters", tags=["Counters"])


@router.post("", status_code=201, response_model=CounterOut, summary="Create a counter")
def create_counter(body: CounterCreate, background: BackgroundTasks):
    with db(write=True) as conn:
        result = services.create_counter(conn, body.name, body.queue_ids)
    background.add_task(manager.broadcast_many, result["queue_ids"])   # more capacity -> shorter waits
    return result


@router.get("", response_model=list[CounterOut], summary="List counters")
def list_counters():
    with db() as conn:
        return services.list_counters(conn)


@router.get("/{counter_id}", response_model=CounterOut, summary="Get one counter")
def get_counter(counter_id: int):
    with db() as conn:
        return services.get_counter(conn, counter_id)


@router.patch("/{counter_id}/availability", response_model=CounterOut,
              summary="Open or close a counter (e.g. lunch break)")
def set_availability(counter_id: int, body: CounterAvailability, background: BackgroundTasks):
    with db(write=True) as conn:
        result = services.set_counter_active(conn, counter_id, body.active)
    background.add_task(manager.broadcast_many, result["queue_ids"])
    return result


@router.post("/{counter_id}/next", response_model=TokenOut, summary="Call the next eligible customer",
             description="Picks the highest-priority, longest-waiting customer from any queue this "
                         "counter serves and marks them PROCESSING. Atomic: two counters can never "
                         "receive the same customer.")
def call_next(counter_id: int, background: BackgroundTasks):
    with db(write=True) as conn:
        result = services.call_next(conn, counter_id)
        queue_ids = services.counter_queue_ids(conn, counter_id)
    background.add_task(manager.broadcast_many, queue_ids)
    return result
