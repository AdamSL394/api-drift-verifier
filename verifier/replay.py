"""Replay: rerun saved verified calls with no LLM, rerun the gate, classify.

Per capability, exactly one of:
  PASS              status and schema match
  BUSINESS_OUTCOME  a documented error response (e.g. 404 member not found): expected, not a crash
  DRIFT             the response contradicts the docs: field, expected, observed
  ERROR             the call itself failed: step, expected, observed (policy, network, 5xx)

This module must never import the agent or the Anthropic SDK.
"""

import httpx

from verifier.calls import build_url
from verifier.gate import check_response
from verifier.models import Artifact, Capability, Endpoint, Mismatch, Param, ReplayResult
from verifier.policy import Policy, PolicyViolation


def to_endpoint(cap: Capability) -> Endpoint:
    """Rebuild the gate's view of an endpoint from the artifact alone."""
    params = [Param(name=i.name, type=i.type, required=i.required,
                    location="path" if "{" + i.name + "}" in cap.path else "query")
              for i in cap.inputs]
    return Endpoint(id=cap.id, method=cap.method, path=cap.path, params=params,
                    success_status=cap.success_status, response_schema=cap.response_schema,
                    error_responses=cap.error_responses)


def replay_capability(cap: Capability, base_url: str, policy: Policy, http) -> ReplayResult:
    endpoint = to_endpoint(cap)
    path_params = {p.name: cap.request_example[p.name] for p in endpoint.params
                   if p.location == "path" and p.name in cap.request_example}
    query_params = {p.name: cap.request_example[p.name] for p in endpoint.params
                    if p.location == "query" and p.name in cap.request_example}
    url = build_url(base_url, cap.path, path_params)

    try:
        policy.check(cap.method, url)
    except PolicyViolation as e:
        return ReplayResult(id=cap.id, result="ERROR", step="policy",
                            expected="call allowed", observed=str(e), message=str(e))

    try:
        response = http.get(url, params=query_params)
    except httpx.HTTPError as e:
        observed = f"{type(e).__name__}: {e}"
        return ReplayResult(id=cap.id, result="ERROR", step="request",
                            expected="HTTP response", observed=observed, message=observed)

    status = response.status_code
    gate = check_response(endpoint, status, response.content)
    if gate.verified:
        return ReplayResult(id=cap.id, result="PASS", status_code=status)

    first = gate.errors[0]
    if first.check == "documented_error":
        return ReplayResult(id=cap.id, result="BUSINESS_OUTCOME", status_code=status, message=first.message)
    if status >= 500:
        return ReplayResult(id=cap.id, result="ERROR", status_code=status, step="status",
                            expected=first.expected, observed=str(status), message=first.message)
    return ReplayResult(id=cap.id, result="DRIFT", status_code=status,
                        drift=[Mismatch(field=e.field, expected=e.expected, observed=e.observed) for e in gate.errors],
                        message="; ".join(e.message for e in gate.errors))


def replay(artifact: Artifact, allowed_hosts: set[str], http=None) -> list[ReplayResult]:
    """Replay every verified capability. Drift/unresolved ones have no trusted call to replay."""
    policy = Policy(allowed_hosts=allowed_hosts)
    caps = [c for c in artifact.capabilities if c.status == "verified"]
    if http is not None:
        return [replay_capability(c, artifact.base_url, policy, http) for c in caps]
    with httpx.Client(timeout=5.0, follow_redirects=False) as client:
        return [replay_capability(c, artifact.base_url, policy, client) for c in caps]
