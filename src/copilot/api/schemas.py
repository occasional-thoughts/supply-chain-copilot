"""Request and response shapes for the Copilot API. They become the API documentation."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictIn(BaseModel):
    """Base for everything a client sends. Unknown fields are an error, not silently ignored (no mass assignment)."""

    model_config = ConfigDict(extra="forbid")


class ScenarioOut(BaseModel):
    id: str
    name: str
    parent_id: str | None
    status: str = Field(description="draft or committed")
    changes: list[dict[str, Any]]
    committed_by: str | None


class CreateScenarioIn(StrictIn):
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def _no_control_characters(cls, value: str) -> str:
        # A NUL byte makes PostgreSQL refuse the row (a 500), and a newline can fake a second line in logs and reports.
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("must not contain control characters or line breaks")
        return value

    parent_id: str | None = Field(None, description="Branch from this scenario instead of the baseline")
    changes: list[dict[str, Any]] = Field(
        default_factory=list,
        max_length=50,
        description='Each change has a "type", e.g. {"type": "PortClosure", "port": "Chennai", '
        '"start": "2027-01-04", "days": 10}',
    )


class AddChangesIn(StrictIn):
    changes: list[dict[str, Any]] = Field(min_length=1, max_length=50)


class LoginIn(StrictIn):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Seconds until the token stops working")
    username: str
    role: str


class MeOut(BaseModel):
    username: str
    role: str = Field(description="viewer, planner or approver")


class SecurityEventOut(BaseModel):
    time: str
    event: str
    username: str
    detail: str = ""


class CommitIn(StrictIn):
    """Nothing to send. The approver is whoever is logged in; a body that names one is refused, not ignored."""


class CommitOut(BaseModel):
    scenario_id: str
    baseline_version: int
    approved_by: str = Field(description="The logged-in approver, taken from the token")


class KpisOut(BaseModel):
    scenario_id: str
    kpis: dict[str, float | int]


class OrderResultOut(BaseModel):
    order_id: str
    customer: str
    item_id: str
    qty: int
    due_date: date
    ready_date: date
    late_days: int
    cause_chain: list[str] = Field(description="Item ids from the ordered item down to the root cause")


class PlannedOrderOut(BaseModel):
    id: str
    item_id: str
    action: str = Field(description="make or buy")
    qty: int
    need_date: date
    release_date: date
    receipt_date: date | None
    late_days: int


class CompareRowOut(BaseModel):
    scenario_id: str | None
    name: str
    kpis: dict[str, float | int]
    on_time_rate_delta: float = Field(description="Percentage points versus the reference")
    late_orders_delta: int
    newly_late: list[str]
    recovered: list[str]
    extra_cost: float = Field(description="Made-up cost units, for comparing options")


class FixOut(BaseModel):
    name: str
    rationale: str
    changes: list[dict[str, Any]]


class EventOut(BaseModel):
    time: str
    event: str
    scenario_id: str
    by: str
    detail: str = ""


class WebhookIn(StrictIn):
    url: str = Field(max_length=2000, description="Public http or https address that will receive the events")
    secret: str | None = Field(None, min_length=8, max_length=200, description="Used to sign deliveries. Generated if omitted.")


class WebhookOut(BaseModel):
    id: str
    url: str


class WebhookCreatedOut(WebhookOut):
    secret: str = Field(description="Shown only once. Store it to verify signatures.")


class HealthOut(BaseModel):
    status: str = Field(description="ok, or degraded when the database cannot be reached (the HTTP status is then 503)")
    erp: str = Field(description="reachable or unreachable. The service stays up without the ERP; it just cannot load a baseline.")
    database: str = Field("reachable", description="reachable or unreachable")


class ChatIn(StrictIn):
    question: str = Field(min_length=3, max_length=500, description="A question for the planning assistant, in plain words")


class ChatStepOut(BaseModel):
    kind: str = Field(description="tool, error, clarify or final")
    action: str = ""
    arguments: dict[str, Any] = Field(default_factory=dict)
    summary: str = Field("", description="The tool's one-sentence result, or the error message")


class ChatSourceOut(BaseModel):
    ref: int = Field(description="Number used by the figures below, in the order the tool calls ran")
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    headline: str = Field("", description="The tool's one-sentence result")


class ChatFigureOut(BaseModel):
    text: str = Field(description="A number or id exactly as written in the answer")
    origin: str = Field(description="tool, question, derived (a difference of tool numbers) or none (unsupported)")
    refs: list[int] = Field(default_factory=list, description="Sources that contain it")


class ChatOut(BaseModel):
    answer: str
    scenarios_created: list[str] = Field(description="What-if scenarios the assistant created. It cannot approve any of them.")
    steps: list[ChatStepOut] = Field(description="What the assistant did, in order")
    ungrounded: list[str] = Field(description="Numbers or ids in the answer that no tool produced. Empty means every figure is traceable.")
    stopped_because: str
    sources: list[ChatSourceOut] = Field(default_factory=list, description="The tool calls the answer's figures came from. Built by code, not written by the model.")
    figures: list[ChatFigureOut] = Field(default_factory=list, description="Every number and id in the answer and where it came from")


# ---- incidents -------------------------------------------------------------------------------------------------------


class IncidentIn(StrictIn):
    """A disruption notice. Only port closures are understood so far."""

    kind: Literal["port_closure"] = "port_closure"
    port: str = Field(min_length=1, max_length=60, description="A port some supplier ships through, for example Chennai")
    days: int = Field(ge=1, le=120, description="How many days the port is closed")
    start_in_days: int = Field(0, ge=0, le=365, description="Days after the plan start that the closure begins")
    source: str = Field("api", max_length=60, description="Where the notice came from (a person, a feed, a test)")
    note: str = Field("", max_length=300, description="Free text kept with the incident; never shown to the language model")
    target_on_time_percent: float | None = Field(None, ge=0, le=100, description="Default: one point below the normal plan's on-time rate")
    max_cost: float | None = Field(None, ge=0, description="Do not recommend a response that costs more than this (made-up units)")

    @field_validator("port", "source", "note")
    @classmethod
    def _plain_text(cls, value: str) -> str:
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("must not contain control characters or line breaks")
        return value.strip()


class IncidentDecisionIn(StrictIn):
    note: str = Field("", max_length=300)

    @field_validator("note")
    @classmethod
    def _plain_text(cls, value: str) -> str:
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("must not contain control characters or line breaks")
        return value.strip()


class IncidentOut(BaseModel):
    id: str
    kind: str
    port: str
    days: int
    start_in_days: int
    source: str
    note: str
    received_at: str
    created_by: str
    status: str = Field(description="received, investigating, awaiting_approval, no_action_needed, no_response_found, approved, rejected or failed")
    baseline_version: int | None
    disruption_scenario_id: str | None
    response_scenario_id: str | None
    memo: dict[str, Any] | None = Field(description="The decision memo: every number comes from the planning engine")
    decided_by: str | None
    decided_at: str | None
    decision_note: str
    error: str


class IncidentDecisionOut(BaseModel):
    incident_id: str
    status: str
    baseline_version: int | None = None
    decided_by: str
