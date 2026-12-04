"""Agent loop: the LLM proposes, code executes and judges.

Per endpoint, up to 1 + MAX_RETRIES attempts:
  1. propose  (LLM)   parameter values only, as a typed Proposal
  2. validate (code)  names documented, required ones present
  3. policy   (code)  host allowlist, GET only, call cap
  4. execute  (code)  one HTTP GET, no redirects
  5. gate     (code)  status documented, raw body vs documented schema
On failure, the exact error goes back to the LLM for the next attempt.

Outcome, decided by code:
  verified    the gate passed
  drift       a valid call reached the documented success status, but the body broke the schema
              (sticky: a later bad guess or empty result cannot erase it)
  unresolved  no attempt ever formed a valid call (bad params, 404s, empty results, policy,
              network, LLM failure)
"""

import json
from datetime import datetime, timezone
from typing import Callable

import anthropic
import httpx

from verifier.calls import build_url
from verifier.gate import check_response
from verifier.models import Endpoint, EndpointOutcome, GateError, Proposal
from verifier.policy import Policy, PolicyViolation

MAX_RETRIES = 2
MODEL = "claude-opus-5-5"
SCHEMA_CHECKS = {"json_parse", "required_fields", "schema_valid"}  # body contradicts the docs

Proposer = Callable[[Endpoint, list[str]], Proposal]


class ProposalError(Exception):
    """The LLM could not produce a proposal (API error, refusal, unparseable output)."""


class InvalidProposal(Exception):
    """The proposal does not match the documented parameters."""


# ---- LLM: proposes only ------------------------------------------------------------

SYSTEM_PROMPT = """You propose parameter values for one documented GET call to an HTTP API.

You get the endpoint's documentation as JSON. Return a value for every required parameter, \
and for optional parameters only when they help. All values are strings.

When a parameter has a documented "example", use that exact value. Do not invent IDs.

If earlier attempts failed, you will see the values you proposed and the exact error from the \
verifier. Change your values to fix that error.

You only propose values. Code makes the call and decides whether it passed."""


def claude_proposer(client: anthropic.Anthropic | None = None) -> Proposer:
    client = client or anthropic.Anthropic()

    def propose(endpoint: Endpoint, history: list[str]) -> Proposal:
        docs = endpoint.model_dump_json(include={"method", "path", "params"}, indent=2)
        content = f"Endpoint documentation:\n{docs}"
        if history:
            content += "\n\nEarlier attempts:\n" + "\n".join(history)
        try:
            response = client.messages.parse(
                model=MODEL,
                max_tokens=4096,
                output_config={"effort": "low"},
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": content}],
                output_format=Proposal,
            )
        except anthropic.APIError as e:
            raise ProposalError(f"{type(e).__name__}: {e.message}") from None
        if response.stop_reason != "end_turn" or response.parsed_output is None:
            raise ProposalError(f"no proposal (stop_reason={response.stop_reason})")
        return response.parsed_output

    return propose


# ---- Code: validates, executes, judges ---------------------------------------------

def validate_proposal(endpoint: Endpoint, proposal: Proposal) -> tuple[dict, dict]:
    """Split proposed values into (path_params, query_params), or raise InvalidProposal."""
    documented = {p.name: p for p in endpoint.params}
    values = {}
    for p in proposal.params:
        if p.name in values:
            raise InvalidProposal(f"parameter {p.name!r} proposed twice")
        if p.name not in documented:
            raise InvalidProposal(f"unknown parameter {p.name!r} (documented: {sorted(documented)})")
        values[p.name] = p.value

    for name, param in documented.items():
        if param.required and not values.get(name):
            raise InvalidProposal(f"missing required parameter {name!r}")

    path_params = {n: v for n, v in values.items() if documented[n].location == "path"}
    query_params = {n: v for n, v in values.items() if documented[n].location == "query"}
    return path_params, query_params


def run_endpoint(endpoint: Endpoint, base_url: str, policy: Policy, propose: Proposer,
                 http: httpx.Client, max_retries: int = MAX_RETRIES) -> EndpointOutcome:
    history: list[str] = []
    call: dict[str, str] = {}
    last_error: str | None = None
    drift_errors: list[GateError] | None = None  # set once a valid call hits a schema mismatch
    attempts = 0

    def outcome(status, errors=(), verified_at=None):
        return EndpointOutcome(endpoint_id=endpoint.id, status=status, call=call, attempts=attempts,
                               last_error=last_error, gate_errors=list(errors), verified_at=verified_at)

    def feedback(error: str):
        history.append(f"Attempt {attempts}: you proposed {json.dumps(call)}. Error: {error}")

    while attempts < 1 + max_retries:
        attempts += 1

        try:
            proposal = propose(endpoint, history)
        except ProposalError as e:
            last_error = f"proposal failed: {e}"
            continue
        call = {p.name: p.value for p in proposal.params}

        try:
            path_params, query_params = validate_proposal(endpoint, proposal)
        except InvalidProposal as e:
            last_error = f"invalid proposal: {e}"
            feedback(last_error)
            continue

        url = build_url(base_url, endpoint.path, path_params)
        try:
            policy.check("GET", url)
        except PolicyViolation as e:
            last_error = f"policy: {e}"
            break  # a retry cannot fix a policy rejection

        try:
            response = http.get(url, params=query_params)
        except httpx.HTTPError as e:
            last_error = f"request failed: {type(e).__name__}: {e}"
            feedback(last_error)
            continue

        result = check_response(endpoint, response.status_code, response.content)
        if result.verified:
            last_error = None
            return outcome("verified", verified_at=datetime.now(timezone.utc))

        last_error = "; ".join(e.message for e in result.errors)
        if any(e.check in SCHEMA_CHECKS for e in result.errors):
            drift_errors, drift_call = result.errors, call
        feedback(last_error)

    if drift_errors is not None:
        call = drift_call  # save the call that produced the evidence, so replay reproduces it
        last_error = "; ".join(e.message for e in drift_errors)
        return outcome("drift", drift_errors)
    return outcome("unresolved")


def run(endpoints: list[Endpoint], base_url: str, propose: Proposer,
        allowed_hosts: set[str]) -> list[EndpointOutcome]:
    policy = Policy(allowed_hosts=allowed_hosts)  # one call budget for the whole run
    with httpx.Client(timeout=5.0, follow_redirects=False) as http:
        return [run_endpoint(ep, base_url, policy, propose, http) for ep in endpoints]
