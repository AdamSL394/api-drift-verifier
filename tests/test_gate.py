import json

import pytest

from mock_server.app import app
from mock_server.data import ACCOUNTS, MEMBERS
from verifier.gate import check_response
from verifier.normalizer import normalize

MEMBER = MEMBERS["12345"]
DRIFTED_MEMBER = {  # what the server returns with DRIFT=1
    "id": "12345", "email": "ada@example.com", "balance": "1520.75",
    "status": "active", "full_name": "Ada Lovelace",
}


@pytest.fixture(scope="module")
def ep():
    return {e.id: e for e in normalize(app.openapi())}


def body(obj) -> str:
    return json.dumps(obj)


# ---- Pass ---------------------------------------------------------------------

def test_valid_member_is_verified(ep):
    result = check_response(ep["get_member"], 200, body(MEMBER))
    assert result.verified is True
    assert result.errors == []


def test_valid_list_is_verified(ep):
    assert check_response(ep["search_members"], 200, body([MEMBER])).verified


def test_empty_list_is_not_evidence(ep):
    # [] passes any array schema without checking a single item.
    result = check_response(ep["search_members"], 200, body([]))
    assert result.verified is False
    [err] = result.errors
    assert err.check == "empty_result"
    assert (err.field, err.expected, err.observed) == ("body", "at least one item", "[]")


def test_valid_account_balance_is_verified(ep):
    assert check_response(ep["get_account_balance"], 200, body(ACCOUNTS["ACC-001"])).verified


def test_accepts_raw_bytes(ep):
    assert check_response(ep["get_member"], 200, body(MEMBER).encode()).verified


# ---- Status --------------------------------------------------------------------

def test_undocumented_status_fails(ep):
    result = check_response(ep["get_member"], 500, body({"detail": "internal server error"}))
    assert result.verified is False
    [err] = result.errors
    assert err.check == "status_in_documented"
    assert err.field == "status"
    assert err.expected == "[200, 404, 422]"
    assert err.observed == "500"
    assert err.message == "status 500 is not documented for GET /members/{member_id} (documented: [200, 404, 422])"


def test_documented_error_status_fails_with_server_message(ep):
    result = check_response(ep["get_member"], 404, body({"detail": "member not found"}))
    assert result.verified is False
    [err] = result.errors
    assert err.check == "documented_error"
    assert err.expected == "200"
    assert err.observed == "404"
    assert err.message == 'documented error 404 (Member not found): {"detail": "member not found"}'


# ---- Body ------------------------------------------------------------------------

def test_non_json_body_fails(ep):
    [err] = check_response(ep["get_member"], 200, "<html>oops</html>").errors
    assert err.check == "json_parse"
    assert err.field == "body"
    assert err.message.startswith("body is not valid JSON: Expecting value")


def test_missing_required_field_fails(ep):
    member = {k: v for k, v in MEMBER.items() if k != "name"}
    [err] = check_response(ep["get_member"], 200, body(member)).errors
    assert err.check == "required_fields"
    assert err.field == "$.name"
    assert (err.expected, err.observed) == ("present", "missing")
    assert err.message == "$: 'name' is a required property"


def test_each_missing_field_is_reported_separately(ep):
    member = {k: v for k, v in MEMBER.items() if k not in ("name", "email")}
    errors = check_response(ep["get_member"], 200, body(member)).errors
    assert sorted(e.field for e in errors) == ["$.email", "$.name"]


def test_wrong_type_fails_with_exact_jsonschema_message(ep):
    member = {**MEMBER, "balance": "1520.75"}
    [err] = check_response(ep["get_member"], 200, body(member)).errors
    assert err.check == "schema_valid"
    assert err.field == "$.balance"
    assert (err.expected, err.observed) == ("number", "string")
    assert err.message == "$.balance: '1520.75' is not of type 'number'"


def test_body_is_not_coerced(ep):
    # pydantic would turn "1520" into 1520.0 and pass. The gate must not.
    member = {**MEMBER, "balance": "1520"}
    assert check_response(ep["get_member"], 200, body(member)).verified is False


def test_drift_in_list_item_points_at_the_item(ep):
    [err] = check_response(ep["search_members"], 200, body([MEMBER, {**MEMBER, "balance": "1"}])).errors
    assert err.field == "$[1].balance"


def test_full_drift_reports_every_error_required_first(ep):
    result = check_response(ep["get_member"], 200, body(DRIFTED_MEMBER))
    assert result.verified is False
    assert [(e.check, e.field) for e in result.errors] == [
        ("required_fields", "$.name"),
        ("schema_valid", "$.balance"),
    ]


def test_drifted_account_balance_fails(ep):
    account = {**ACCOUNTS["ACC-001"], "balance": "1520.75"}
    [err] = check_response(ep["get_account_balance"], 200, body(account)).errors
    assert (err.field, err.expected, err.observed) == ("$.balance", "number", "string")
