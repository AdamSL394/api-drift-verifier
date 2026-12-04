"""Fetch an OpenAPI doc and flatten it into GET-only Endpoint models.

All $refs are resolved inline, so each response schema is self-contained and
can be handed straight to jsonschema by the gate.
"""

import os
import sys

import httpx

from verifier.models import DocumentedError, Endpoint, Param

DEFAULT_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")


def fetch_openapi(base_url: str, timeout: float = 5.0) -> dict:
    resp = httpx.get(f"{base_url}/openapi.json", timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def resolve_refs(node, doc: dict):
    """Replace every {"$ref": "#/..."} with the schema it points to."""
    if isinstance(node, dict):
        if "$ref" in node:
            target = doc
            for part in node["$ref"].removeprefix("#/").split("/"):
                target = target[part]
            return resolve_refs(target, doc)
        return {k: resolve_refs(v, doc) for k, v in node.items()}
    if isinstance(node, list):
        return [resolve_refs(v, doc) for v in node]
    return node


def json_schema_of(response: dict, doc: dict) -> dict | None:
    schema = response.get("content", {}).get("application/json", {}).get("schema")
    return resolve_refs(schema, doc) if schema is not None else None


def normalize(doc: dict) -> list[Endpoint]:
    endpoints = []
    for path, ops in doc.get("paths", {}).items():
        op = ops.get("get")
        if op is None:  # GET only: everything else is out of scope
            continue

        params = []
        for p in op.get("parameters", []):
            p = resolve_refs(p, doc)
            if p["in"] not in ("path", "query"):  # header/cookie (auth) is a documented cut
                continue
            schema = p.get("schema", {})
            example = p.get("example", (schema.get("examples") or [None])[0])
            params.append(Param(
                name=p["name"],
                location=p["in"],
                type=schema.get("type", "string"),
                required=p.get("required", p["in"] == "path"),
                description=p.get("description"),
                example=None if example is None else str(example),
            ))

        success_status, response_schema, errors = None, None, []
        for code, response in op.get("responses", {}).items():
            status = int(code)
            if 200 <= status < 300 and success_status is None:
                success_status = status
                response_schema = json_schema_of(response, doc) or {}
            elif status >= 400:
                errors.append(DocumentedError(
                    status=status,
                    description=response.get("description", ""),
                    body_schema=json_schema_of(response, doc),
                ))

        if success_status is None:
            raise ValueError(f"GET {path} documents no 2xx response")

        endpoints.append(Endpoint(
            id=op.get("operationId", f"get_{path}"),
            method="GET",
            path=path,
            params=params,
            success_status=success_status,
            response_schema=response_schema,
            error_responses=errors,
        ))
    return endpoints


if __name__ == "__main__":
    base_url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_BASE_URL
    for ep in normalize(fetch_openapi(base_url)):
        print(ep.model_dump_json(indent=2))
