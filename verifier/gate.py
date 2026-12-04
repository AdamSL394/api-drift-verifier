"""Gate: decides verified vs failure. Plain code, never the LLM.

Checks, in order:
  1. status_in_documented: the status code appears in the docs.
  2. documented_error: the status is a documented error, not the success status.
  3. json_parse: the body is JSON.
  4. empty_result: an empty list passes any array schema vacuously, so it is not evidence.
  5. required_fields / schema_valid: the body validates against the documented schema.

The body is validated exactly as received: json.loads on the raw bytes, no
pydantic, no coercion. "1520.75" stays a string and fails a "number" schema.
"""

import json

from jsonschema import Draft202012Validator

from verifier.models import Endpoint, GateError, GateResult

JSON_TYPES = {bool: "boolean", int: "integer", float: "number", str: "string",
              list: "array", dict: "object", type(None): "null"}


def check_response(endpoint: Endpoint, status_code: int, body: bytes | str) -> GateResult:
    errors = _check_status(endpoint, status_code, body)
    if not errors:
        errors = _check_body(endpoint.response_schema, body)
    return GateResult(verified=not errors, errors=errors)


def _check_status(endpoint: Endpoint, status: int, body: bytes | str) -> list[GateError]:
    documented = sorted([endpoint.success_status] + [e.status for e in endpoint.error_responses])

    if status not in documented:
        return [GateError(
            check="status_in_documented", field="status",
            expected=str(documented), observed=str(status),
            message=f"status {status} is not documented for {endpoint.method} {endpoint.path} (documented: {documented})",
        )]

    if status != endpoint.success_status:
        doc = next(e for e in endpoint.error_responses if e.status == status)
        text = body.decode(errors="replace") if isinstance(body, bytes) else body
        return [GateError(
            check="documented_error", field="status",
            expected=str(endpoint.success_status), observed=str(status),
            message=f"documented error {status} ({doc.description}): {text}",
        )]

    return []


def _check_body(schema: dict, body: bytes | str) -> list[GateError]:
    try:
        data = json.loads(body)
    except json.JSONDecodeError as e:
        return [GateError(check="json_parse", field="body", expected="JSON",
                          observed="not JSON", message=f"body is not valid JSON: {e}")]

    if data == [] and schema.get("type") == "array":
        return [GateError(check="empty_result", field="body", expected="at least one item", observed="[]",
                          message="empty list: no items to validate against the documented schema")]

    found = list(Draft202012Validator(schema).iter_errors(data))
    # Missing fields first, then by location, so results are stable.
    found.sort(key=lambda e: (e.validator != "required", [str(p) for p in e.absolute_path]))
    return [_to_gate_error(e) for e in found]


def _to_gate_error(err) -> GateError:
    path = _json_path(err.absolute_path)

    if err.validator == "required":
        # jsonschema emits one error per missing field: "'name' is a required property"
        missing = next(f for f in err.validator_value
                       if f not in err.instance and err.message.startswith(repr(f)))
        return GateError(check="required_fields", field=f"{path}.{missing}",
                         expected="present", observed="missing", message=f"{path}: {err.message}")

    if err.validator == "type":
        expected, observed = str(err.validator_value), JSON_TYPES.get(type(err.instance), "unknown")
    else:
        expected, observed = json.dumps(err.validator_value), json.dumps(err.instance)
    return GateError(check="schema_valid", field=path,
                     expected=expected, observed=observed, message=f"{path}: {err.message}")


def _json_path(parts) -> str:
    return "$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in parts)
