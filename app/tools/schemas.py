"""Pydantic input/output schemas for agent tools (API §6).

Note: business_id and customer_id are NEVER accepted from LLM input;
they are always injected server-side via ToolContext.
"""
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CheckSlotsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_id: int = Field(gt=0)
    target_date: date
    staff_id: int | None = Field(default=None, gt=0)
    # Named-staff constraint (G8b): "Priya se hi karwana hai". Resolved
    # server-side against active staff; staff_id wins when both are given.
    staff_name: str | None = Field(default=None, min_length=1, max_length=100)


class BookAppointmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_id: int = Field(gt=0)
    staff_id: int = Field(gt=0)
    starts_at: datetime
    idempotency_key: str = Field(min_length=4, max_length=128)


class RescheduleAppointmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Optional: when omitted, server resolves the customer's next confirmed booking.
    appointment_id: int | None = Field(default=None, gt=0)
    new_starts_at: datetime


class CancelAppointmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Optional: when omitted, server resolves the customer's next confirmed booking.
    appointment_id: int | None = Field(default=None, gt=0)


class GetLivePricesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchKBInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=500)


class RequestHandoffInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Literal[
        "rag_miss",
        "grounding_fail",
        "complaint",
        "unclear",
        "provider_fail",
        "rate_limit",
        "customer_request",
        "unknown_price",
    ]
    summary: str = Field(min_length=1, max_length=500)
