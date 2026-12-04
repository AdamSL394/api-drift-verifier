import pytest

from verifier.policy import Policy, PolicyViolation

BASE = "http://127.0.0.1:8000"


@pytest.fixture
def policy():
    return Policy(allowed_hosts={"127.0.0.1", "localhost"})


def test_allows_get_to_allowlisted_host(policy):
    policy.check("GET", f"{BASE}/members/12345")
    policy.check("get", "http://localhost:8000/members?query=ada")
    assert policy.calls_made == 2


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_rejects_non_get(policy, method):
    with pytest.raises(PolicyViolation, match=f"method {method} not allowed"):
        policy.check(method, f"{BASE}/members/12345")


@pytest.mark.parametrize("url", [
    "http://evil.com/members/12345",
    "http://127.0.0.1.evil.com/members",     # allowlisted host as a prefix
    "http://127.0.0.1@evil.com/members",     # allowlisted host as userinfo
    "https://api.example.org/",
])
def test_rejects_hosts_not_on_allowlist(policy, url):
    with pytest.raises(PolicyViolation, match="host .* not in allowlist"):
        policy.check("GET", url)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://127.0.0.1/x"])
def test_rejects_non_http_schemes(policy, url):
    with pytest.raises(PolicyViolation, match="scheme .* not allowed"):
        policy.check("GET", url)


def test_caps_calls_per_run(policy):
    for _ in range(20):
        policy.check("GET", f"{BASE}/members/12345")
    with pytest.raises(PolicyViolation, match="call cap of 20 reached"):
        policy.check("GET", f"{BASE}/members/12345")
    assert policy.calls_made == 20


def test_rejected_calls_do_not_use_budget(policy):
    with pytest.raises(PolicyViolation):
        policy.check("POST", f"{BASE}/members")
    with pytest.raises(PolicyViolation):
        policy.check("GET", "http://evil.com/")
    assert policy.calls_made == 0


def test_cap_is_configurable():
    policy = Policy(allowed_hosts={"127.0.0.1"}, max_calls=1)
    policy.check("GET", f"{BASE}/members/12345")
    with pytest.raises(PolicyViolation):
        policy.check("GET", f"{BASE}/members/12345")
