import json
import subprocess
import sys
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from mock_server.app import app
from verifier.artifact import build_artifact, load_artifact, save_artifact
from verifier.models import EndpointOutcome
from verifier.normalizer import normalize
from verifier.replay import replay

BASE = "http://testserver"
HOSTS = {"testserver"}
CALLS = {"get_member": {"member_id": "12345"}, "search_members": {"query": "ada"},
         "get_account_balance": {"account_id": "ACC-001"}}


def verified(endpoint_id):
    return EndpointOutcome(endpoint_id=endpoint_id, status="verified", call=CALLS[endpoint_id], attempts=1,
                           last_error=None, gate_errors=[], verified_at=datetime.now(timezone.utc))


@pytest.fixture
def endpoints():
    return normalize(app.openapi())


@pytest.fixture
def artifact(endpoints):
    return build_artifact("mock-members-api", BASE, endpoints, [verified(e.id) for e in endpoints])


@pytest.fixture
def http():
    return TestClient(app)


def by_id(results):
    return {r.id: r for r in results}


# ---- Artifact ------------------------------------------------------------------------

def test_artifact_matches_spec_shape(artifact, tmp_path):
    path = save_artifact(artifact, tmp_path / "artifacts" / "artifact.json")
    raw = json.loads(path.read_text())

    assert raw["artifact_version"] == "1.0"
    assert raw["api_name"] == "mock-members-api"
    assert raw["base_url"] == BASE
    cap = next(c for c in raw["capabilities"] if c["id"] == "get_member")
    assert cap["method"] == "GET" and cap["path"] == "/members/{member_id}"
    assert cap["inputs"] == [{"name": "member_id", "type": "string", "required": True}]
    assert cap["request_example"] == {"member_id": "12345"}
    assert cap["response_schema"]["properties"]["balance"]["type"] == "number"
    assert cap["checks"] == ["status_in_documented", "required_fields", "schema_valid"]
    assert cap["status"] == "verified"
    assert cap["evidence"]["attempts"] == 1 and cap["evidence"]["last_error"] is None
    assert cap["evidence"]["verified_at"]

    assert load_artifact(path) == artifact  # round-trips as a typed model


def test_drift_and_unresolved_are_recorded(endpoints):
    outcomes = [
        verified("get_member"),
        EndpointOutcome(endpoint_id="search_members", status="drift", call={"query": "ada"}, attempts=3,
                        last_error="$[0].balance: '1' is not of type 'number'", gate_errors=[], verified_at=None),
        EndpointOutcome(endpoint_id="get_account_balance", status="unresolved", call={"account_id": "X"},
                        attempts=3, last_error="documented error 404", gate_errors=[], verified_at=None),
    ]
    caps = {c.id: c for c in build_artifact("api", BASE, endpoints, outcomes).capabilities}
    assert caps["search_members"].status == "drift"
    assert caps["search_members"].evidence.last_error.startswith("$[0].balance")
    assert caps["get_account_balance"].status == "unresolved"


def test_credentials_in_base_url_are_never_written(endpoints):
    with pytest.raises(ValueError, match="credentials"):
        build_artifact("api", "http://user:secret@127.0.0.1:8000", endpoints, [verified(e.id) for e in endpoints])


# ---- Replay --------------------------------------------------------------------------

def test_replay_passes_when_api_matches_docs(artifact, http):
    results = replay(artifact, HOSTS, http)
    assert {r.id: r.result for r in results} == {
        "get_member": "PASS", "search_members": "PASS", "get_account_balance": "PASS"}


def test_replay_reports_documented_error_as_business_outcome(artifact, http):
    cap = next(c for c in artifact.capabilities if c.id == "get_member")
    cap.request_example = {"member_id": "99999"}
    r = by_id(replay(artifact, HOSTS, http))["get_member"]
    assert r.result == "BUSINESS_OUTCOME"
    assert r.status_code == 404
    assert "member not found" in r.message


def test_replay_reports_drift_with_field_expected_observed(artifact, http, monkeypatch):
    monkeypatch.setenv("DRIFT", "1")
    results = by_id(replay(artifact, HOSTS, http))
    assert all(r.result == "DRIFT" for r in results.values())
    assert [(m.field, m.expected, m.observed) for m in results["get_member"].drift] == [
        ("$.name", "present", "missing"),
        ("$.balance", "number", "string"),
    ]
    assert [(m.field, m.observed) for m in results["get_account_balance"].drift] == [("$.balance", "string")]


def test_replay_reports_5xx_as_error(artifact):
    http = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(503, json={"detail": "down"})))
    r = replay(artifact, HOSTS, http)[0]
    assert (r.result, r.step, r.observed) == ("ERROR", "status", "503")


def test_replay_reports_connection_failure_as_error(artifact):
    def refuse(request):
        raise httpx.ConnectError("connection refused", request=request)

    http = httpx.Client(transport=httpx.MockTransport(refuse))
    r = replay(artifact, HOSTS, http)[0]
    assert (r.result, r.step, r.expected) == ("ERROR", "request", "HTTP response")
    assert r.observed == "ConnectError: connection refused"


def test_replay_enforces_policy(artifact, http):
    r = replay(artifact, {"127.0.0.1"}, http)[0]
    assert (r.result, r.step) == ("ERROR", "policy")
    assert "not in allowlist" in r.observed


def test_replay_only_reruns_verified_capabilities(endpoints, http):
    outcomes = [verified("get_member")] + [
        EndpointOutcome(endpoint_id=i, status="unresolved", call={}, attempts=3, last_error="x",
                        gate_errors=[], verified_at=None)
        for i in ("search_members", "get_account_balance")]
    artifact = build_artifact("api", BASE, endpoints, outcomes)
    assert [r.id for r in replay(artifact, HOSTS, http)] == ["get_member"]


def test_replay_never_loads_the_llm():
    code = "import sys, verifier.replay, verifier.artifact; print('anthropic' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
