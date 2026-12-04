"""Build, save and load the capability artifact. Plain code, no LLM."""

from datetime import datetime, timezone
from pathlib import Path

import httpx

from verifier.models import Artifact, Capability, Endpoint, EndpointOutcome, Evidence, Input

DEFAULT_PATH = Path("artifacts/artifact.json")
CHECKS = ["status_in_documented", "required_fields", "schema_valid"]


def build_artifact(api_name: str, base_url: str, endpoints: list[Endpoint],
                   outcomes: list[EndpointOutcome]) -> Artifact:
    if httpx.URL(base_url).userinfo:
        raise ValueError("base_url contains credentials; refusing to write them to the artifact")

    by_id = {o.endpoint_id: o for o in outcomes}
    capabilities = []
    for ep in endpoints:
        o = by_id[ep.id]
        capabilities.append(Capability(
            id=ep.id,
            method=ep.method,
            path=ep.path,
            inputs=[Input(name=p.name, type=p.type, required=p.required) for p in ep.params],
            request_example=o.call,
            response_schema=ep.response_schema,
            success_status=ep.success_status,
            error_responses=ep.error_responses,
            checks=CHECKS,
            status=o.status,
            evidence=Evidence(attempts=o.attempts, last_error=o.last_error, verified_at=o.verified_at),
        ))
    return Artifact(api_name=api_name, base_url=base_url,
                    generated_at=datetime.now(timezone.utc), capabilities=capabilities)


def save_artifact(artifact: Artifact, path: Path = DEFAULT_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(artifact.model_dump_json(indent=2) + "\n")
    return path


def load_artifact(path: Path = DEFAULT_PATH) -> Artifact:
    return Artifact.model_validate_json(path.read_text())
