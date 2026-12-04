# Docs-vs-Reality API Verifier: one-hour build spec

**One line:** An agent reads an API's docs, tries every documented endpoint for real, and a deterministic gate decides what is verified, what has drifted from the docs, and what is unresolved. Verified calls are saved as a typed artifact that replays with no LLM.

**Why this idea:** The model explores. Plain code verifies. The artifact is reusable. Drift is caught on purpose in the demo.

## Stack
Python 3, FastAPI (mock server), httpx, pydantic + jsonschema, pytest, Claude API for the agent step. Build with Claude Code.

## Flow
1. **Fetch** docs from the mock server (`GET /openapi.json`).
2. **Normalize** into a flat endpoint list: method, path, params (name, type, required), response schema, documented error responses.
3. **Agent step (LLM):** for one endpoint, propose a concrete call (path params and query params).
4. **Policy check (code):** host allowlist, GET only by default, max 20 calls per run. Reject otherwise.
5. **Execute** the call.
6. **Gate (code, never the LLM):** status code is documented, body validates against the documented schema, required fields present.
   - Pass: record as `verified`.
   - Fail: send the exact error back to the agent, max 2 retries.
   - Still failing: record as `drift` (schema mismatch) or `unresolved` (could not form a valid call).
7. **Save artifact** (JSON, below).
8. **Replay mode:** run saved calls with no LLM, re-run the gate, print a structured result.

## Artifact schema (v1)
```json
{
  "artifact_version": "1.0",
  "api_name": "mock-members-api",
  "base_url": "http://localhost:8000",
  "generated_at": "ISO-8601",
  "capabilities": [
    {
      "id": "get_member",
      "method": "GET",
      "path": "/members/{member_id}",
      "inputs": [{"name": "member_id", "type": "string", "required": true}],
      "request_example": {"member_id": "12345"},
      "response_schema": {"type": "object", "required": ["id", "name", "balance"]},
      "checks": ["status_in_documented", "schema_valid"],
      "status": "verified | drift | unresolved",
      "evidence": {"attempts": 1, "last_error": null, "verified_at": "ISO-8601"}
    }
  ]
}
```

## Replay result contract
Per capability, exactly one of:
- `PASS`: status and schema match.
- `BUSINESS_OUTCOME`: a documented error response, such as 404 "member not found". Expected, not a crash.
- `DRIFT`: field, expected, observed.
- `ERROR`: step, expected, observed (timeouts, 5xx, connection failure).

## Mock server
Three endpoints: `GET /members/{id}`, `GET /members?query=`, `GET /accounts/{id}/balance`.
Set `DRIFT=1` to change `balance` from number to string and rename one field, so the demo can catch drift on purpose.

## Safety
Host allowlist, read-only by default, call cap, and no secrets or tokens written to logs or artifacts.

## Build order (60 minutes)
| Min | Task |
|---|---|
| 0-5 | State the scope and the definition of done on camera |
| 5-15 | Mock server and its OpenAPI doc |
| 15-25 | Normalizer and pydantic models |
| 25-40 | Policy check, gate (tests first), agent loop |
| 40-48 | Artifact writer and replay |
| 48-55 | Tests: gate pass/fail, replay PASS and BUSINESS_OUTCOME |
| 55-60 | Demo: replay passes, set `DRIFT=1`, replay shows DRIFT with field, expected and observed |

If you are behind at minute 40, cut the retry loop, never the gate or the replay.

## Cuts (document in README)
Auth, non-GET methods, pagination, parallel calls, and multi-version docs.

## Next steps (what I'd build next)
Writes with human approval, MCP server wrapper that exposes verified capabilities as tools, scheduled drift runs, and an eval set to measure how often the agent forms a valid call.