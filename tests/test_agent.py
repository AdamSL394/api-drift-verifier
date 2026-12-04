"""Agent loop tests. The LLM is replaced by scripted proposers; the API is the real
mock app via TestClient, so the policy, the HTTP call and the gate all run for real."""

import pytest
from fastapi.testclient import TestClient

from mock_server.app import app
from verifier.agent import ProposalError, run_endpoint
from verifier.models import Proposal, ProposedParam
from verifier.normalizer import normalize
from verifier.policy import Policy

BASE = "http://testserver"


@pytest.fixture(scope="module")
def ep():
    return {e.id: e for e in normalize(app.openapi())}


@pytest.fixture
def http():
    return TestClient(app)


@pytest.fixture
def policy():
    return Policy(allowed_hosts={"testserver"})


def scripted(*proposals):
    """A fake LLM that returns proposals in order and records what it was shown."""
    seen = []

    def propose(endpoint, history):
        seen.append(list(history))
        item = proposals[len(seen) - 1]
        if isinstance(item, Exception):
            raise item
        return Proposal(params=[ProposedParam(name=k, value=v) for k, v in item.items()])

    propose.seen = seen
    return propose


def run(ep, policy, http, propose):
    return run_endpoint(ep, BASE, policy, propose, http)


# ---- verified ------------------------------------------------------------------------

def test_good_proposal_is_verified_first_try(ep, policy, http):
    out = run(ep["get_member"], policy, http, scripted({"member_id": "12345"}))
    assert out.status == "verified"
    assert out.attempts == 1
    assert out.call == {"member_id": "12345"}
    assert out.last_error is None and out.verified_at is not None


def test_query_param_endpoint_is_verified(ep, policy, http):
    assert run(ep["search_members"], policy, http, scripted({"query": "ada"})).status == "verified"


def test_retry_sends_exact_gate_error_back_then_verifies(ep, policy, http):
    propose = scripted({"member_id": "99999"}, {"member_id": "12345"})
    out = run(ep["get_member"], policy, http, propose)
    assert out.status == "verified"
    assert out.attempts == 2
    assert propose.seen[0] == []
    assert propose.seen[1] == [
        'Attempt 1: you proposed {"member_id": "99999"}. '
        'Error: documented error 404 (Member not found): {"detail":"member not found"}'
    ]


# ---- unresolved ----------------------------------------------------------------------

def test_never_valid_call_is_unresolved_after_two_retries(ep, policy, http):
    propose = scripted({"member_id": "1"}, {"member_id": "2"}, {"member_id": "3"})
    out = run(ep["get_member"], policy, http, propose)
    assert out.status == "unresolved"
    assert out.attempts == 3
    assert out.call == {"member_id": "3"}
    assert "documented error 404" in out.last_error
    assert policy.calls_made == 3


def test_invalid_proposal_never_reaches_the_network(ep, policy, http):
    propose = scripted({}, {"member_id": "12345", "admin": "true"}, {"member_id": "12345"})
    out = run(ep["get_member"], policy, http, propose)
    assert out.status == "verified"
    assert out.attempts == 3
    assert policy.calls_made == 1  # only the valid proposal was sent
    assert "missing required parameter 'member_id'" in propose.seen[1][0]
    assert "unknown parameter 'admin'" in propose.seen[2][1]


def test_path_values_cannot_escape_their_segment(ep, policy, http):
    propose = scripted(*[{"member_id": "../accounts/ACC-001/balance"}] * 3)
    out = run(ep["get_member"], policy, http, propose)
    assert out.status == "unresolved"
    assert "404" in out.last_error


def test_proposer_failure_counts_as_an_attempt(ep, policy, http):
    propose = scripted(*[ProposalError("RateLimitError: slow down")] * 3)
    out = run(ep["get_member"], policy, http, propose)
    assert out.status == "unresolved"
    assert out.attempts == 3
    assert out.last_error == "proposal failed: RateLimitError: slow down"
    assert policy.calls_made == 0


def test_policy_rejection_stops_without_retry(ep, http):
    policy = Policy(allowed_hosts={"testserver"}, max_calls=0)
    propose = scripted({"member_id": "12345"}, {"member_id": "12345"}, {"member_id": "12345"})
    out = run(ep["get_member"], policy, http, propose)
    assert out.status == "unresolved"
    assert out.attempts == 1
    assert out.last_error == "policy: call cap of 0 reached"


def test_host_not_on_allowlist_is_never_called(ep, http):
    policy = Policy(allowed_hosts={"127.0.0.1"})
    out = run(ep["get_member"], policy, http, scripted({"member_id": "12345"}))
    assert out.status == "unresolved"
    assert out.last_error == "policy: host 'testserver' not in allowlist"


def test_empty_results_are_unresolved_not_verified(ep, policy, http):
    out = run(ep["search_members"], policy, http, scripted(*[{"query": "zzz"}] * 3))
    assert out.status == "unresolved"
    assert "empty list" in out.last_error


# ---- drift ---------------------------------------------------------------------------

def test_dodging_drift_with_an_empty_search_is_still_drift(ep, policy, http, monkeypatch):
    # Seen live: after schema errors, the model searched for a name that matches nobody.
    monkeypatch.setenv("DRIFT", "1")
    propose = scripted({"query": "ada"}, {"query": "zzzxq"}, {"query": "zzzxq"})
    out = run(ep["search_members"], policy, http, propose)
    assert out.status == "drift"
    assert ("$[0].balance", "string") in [(e.field, e.observed) for e in out.gate_errors]


def test_schema_mismatch_is_drift_with_field_expected_observed(ep, policy, http, monkeypatch):
    monkeypatch.setenv("DRIFT", "1")
    propose = scripted(*[{"member_id": "12345"}] * 3)
    out = run(ep["get_member"], policy, http, propose)
    assert out.status == "drift"
    assert out.attempts == 3
    assert [(e.field, e.expected, e.observed) for e in out.gate_errors] == [
        ("$.name", "present", "missing"),
        ("$.balance", "number", "string"),
    ]
    assert "'1520.75' is not of type 'number'" in out.last_error
    assert out.verified_at is None


def test_drift_wins_over_a_later_404(ep, policy, http, monkeypatch):
    # A valid call proved the docs wrong; a later bad guess must not hide that.
    monkeypatch.setenv("DRIFT", "1")
    propose = scripted({"account_id": "ACC-001"}, {"account_id": "NOPE"}, {"account_id": "NOPE"})
    out = run(ep["get_account_balance"], policy, http, propose)
    assert out.status == "drift"
    assert [(e.field, e.observed) for e in out.gate_errors] == [("$.balance", "string")]
    assert "404" not in out.last_error
    assert out.call == {"account_id": "ACC-001"}  # the call that showed drift, not the last guess
