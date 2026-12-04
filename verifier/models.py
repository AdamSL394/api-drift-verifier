"""Typed, flattened view of an API's docs, plus what the agent and gate produce."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class Param(BaseModel):
    name: str
    location: Literal["path", "query"]
    type: str
    required: bool
    description: str | None = None
    example: str | None = None


class DocumentedError(BaseModel):
    status: int
    description: str
    body_schema: dict | None = None


GateCheck = Literal[
    "status_in_documented",  # status code is not in the docs at all
    "documented_error",      # status is a documented error (e.g. 404), not the success status
    "json_parse",            # body is not JSON
    "empty_result",          # empty list: valid, but proves nothing about the item schema
    "required_fields",       # a required field is missing
    "schema_valid",          # any other schema violation (wrong type, etc.)
]


class GateError(BaseModel):
    check: GateCheck
    field: str           # "status", "body", or a JSON path like "$.balance" / "$[0].name"
    expected: str
    observed: str
    message: str         # the exact error, fed back to the agent verbatim


class GateResult(BaseModel):
    verified: bool
    errors: list[GateError]


class Endpoint(BaseModel):
    id: str
    method: Literal["GET"]
    path: str
    params: list[Param]
    success_status: int
    response_schema: dict
    error_responses: list[DocumentedError]


# ---- Agent ----------------------------------------------------------------------
# The LLM can only produce a Proposal: parameter values. Nothing in it can
# express pass/fail. Status is set by code, from the gate.

class ProposedParam(BaseModel):
    name: str
    value: str


class Proposal(BaseModel):
    params: list[ProposedParam]


class EndpointOutcome(BaseModel):
    endpoint_id: str
    status: Literal["verified", "drift", "unresolved"]
    call: dict[str, str]           # name -> value; for drift, the call that showed the drift
    attempts: int
    last_error: str | None
    gate_errors: list[GateError]   # for drift: field / expected / observed
    verified_at: datetime | None


# ---- Artifact (SPEC.md, v1) -------------------------------------------------------
# Extends the spec example with success_status and error_responses: replay needs them
# to rerun the gate and to tell a documented error (BUSINESS_OUTCOME) from drift.

class Input(BaseModel):
    name: str
    type: str
    required: bool


class Evidence(BaseModel):
    attempts: int
    last_error: str | None
    verified_at: datetime | None


class Capability(BaseModel):
    id: str
    method: Literal["GET"]
    path: str
    inputs: list[Input]
    request_example: dict[str, str]
    response_schema: dict
    success_status: int
    error_responses: list[DocumentedError]
    checks: list[str]
    status: Literal["verified", "drift", "unresolved"]
    evidence: Evidence


class Artifact(BaseModel):
    artifact_version: Literal["1.0"] = "1.0"
    api_name: str
    base_url: str
    generated_at: datetime
    capabilities: list[Capability]


# ---- Replay ------------------------------------------------------------------------

class Mismatch(BaseModel):
    field: str
    expected: str
    observed: str


class ReplayResult(BaseModel):
    id: str
    result: Literal["PASS", "BUSINESS_OUTCOME", "DRIFT", "ERROR"]
    status_code: int | None = None
    drift: list[Mismatch] = []   # DRIFT: field, expected, observed
    step: str | None = None      # ERROR: step, expected, observed
    expected: str | None = None
    observed: str | None = None
    message: str | None = None
