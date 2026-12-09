"""Pydantic models: request validation + response shapes (these also drive the Swagger docs)."""
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class Priority(str, Enum):
    NORMAL = "NORMAL"
    SPECIAL = "SPECIAL"        # e.g. elderly, disabled, VIP
    EMERGENCY = "EMERGENCY"


class FinalStatus(str, Enum):
    SERVED = "SERVED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


# ----- requests -----
class QueueCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80, examples=["Cardiology OPD"])
    prefix: str = Field(min_length=1, max_length=5, pattern=r"^[A-Za-z]+$", examples=["C"],
                        description="Letters put in front of the token number (C -> C001).")
    default_service_minutes: float = Field(default=5, gt=0, le=600,
                                           description="Used until enough real service data exists.")


class QueueUpdate(BaseModel):
    default_service_minutes: float = Field(gt=0, le=600)


class CounterCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80, examples=["Counter 1"])
    queue_ids: list[int] = Field(min_length=1, description="Queues this counter is allowed to serve.")


class CounterAvailability(BaseModel):
    active: bool


class TokenCreate(BaseModel):
    priority: Priority = Priority.NORMAL
    customer_name: Optional[str] = Field(default=None, max_length=80)


class StatusUpdate(BaseModel):
    status: FinalStatus


# ----- responses -----
class QueueOut(BaseModel):
    id: int
    name: str
    prefix: str
    default_service_minutes: float
    tokens_issued: int
    created_at: str


class CounterOut(BaseModel):
    id: int
    name: str
    is_active: bool
    queue_ids: list[int]
    current_token: Optional[str] = None


class TokenOut(BaseModel):
    token: str
    queue_id: int
    queue_name: str
    status: str
    priority: str
    customer_name: Optional[str] = None
    counter_id: Optional[int] = None
    counter_name: Optional[str] = None
    created_at: str
    called_at: Optional[str] = None
    finished_at: Optional[str] = None
    position: Optional[int] = Field(default=None, description="1 = next in line. Only while WAITING.")
    customers_ahead: Optional[int] = None
    estimated_wait_minutes: Optional[float] = Field(
        default=None, description="null if no active counter serves this queue, or token is not WAITING.")
