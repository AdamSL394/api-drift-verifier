import pytest

from mock_server.app import app
from verifier.normalizer import normalize


@pytest.fixture
def endpoints():
    # Use the app's doc directly: no network needed.
    return {ep.id: ep for ep in normalize(app.openapi())}


def test_finds_the_three_documented_endpoints(endpoints):
    assert set(endpoints) == {"get_member", "search_members", "get_account_balance"}
    assert all(ep.method == "GET" for ep in endpoints.values())


def test_params_are_flattened(endpoints):
    [p] = endpoints["get_member"].params
    assert (p.name, p.location, p.type, p.required) == ("member_id", "path", "string", True)

    [q] = endpoints["search_members"].params
    assert (q.name, q.location, q.type, q.required) == ("query", "query", "string", True)


def test_param_examples_are_carried_through(endpoints):
    assert endpoints["get_member"].params[0].example == "12345"
    assert endpoints["search_members"].params[0].example == "Ada"
    assert endpoints["get_account_balance"].params[0].example == "ACC-001"


def test_response_schema_is_resolved_inline(endpoints):
    schema = endpoints["get_member"].response_schema
    assert "$ref" not in str(schema)
    assert set(schema["required"]) == {"id", "name", "email", "balance", "status"}
    assert schema["properties"]["balance"]["type"] == "number"

    list_schema = endpoints["search_members"].response_schema
    assert list_schema["type"] == "array"
    assert "$ref" not in str(list_schema)


def test_documented_errors_are_captured(endpoints):
    statuses = {e.status for e in endpoints["get_member"].error_responses}
    assert 404 in statuses
    err = next(e for e in endpoints["get_member"].error_responses if e.status == 404)
    assert err.description == "Member not found"
    assert err.body_schema["required"] == ["detail"]


def test_non_get_and_header_params_are_dropped():
    doc = {
        "paths": {
            "/things": {
                "post": {"responses": {"201": {"description": "created"}}},
                "get": {
                    "operationId": "list_things",
                    "parameters": [
                        {"name": "Authorization", "in": "header", "required": True, "schema": {"type": "string"}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                    ],
                    "responses": {"200": {"description": "ok"}},
                },
            }
        }
    }
    [ep] = normalize(doc)
    assert ep.id == "list_things"
    assert [p.name for p in ep.params] == ["limit"]
    assert ep.params[0].required is False


def test_get_without_success_response_is_rejected():
    doc = {"paths": {"/x": {"get": {"responses": {"404": {"description": "nope"}}}}}}
    with pytest.raises(ValueError):
        normalize(doc)
