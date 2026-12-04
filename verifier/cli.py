"""Command line: run (agent writes the artifact) and replay (no LLM).

    python -m verifier.cli run    [--base-url URL] [--out artifacts/artifact.json]
    python -m verifier.cli replay [--artifact artifacts/artifact.json] [--json]

Replay exits 1 if anything is DRIFT or ERROR, so it can gate CI or a scheduled check.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from verifier.artifact import DEFAULT_PATH, build_artifact, load_artifact, save_artifact
from verifier.normalizer import DEFAULT_BASE_URL, fetch_openapi, normalize

ALLOWED_HOSTS = set(os.getenv("ALLOWED_HOSTS", "127.0.0.1,localhost").split(","))


def cmd_run(args) -> int:
    from verifier.agent import claude_proposer, run  # only `run` needs the LLM

    doc = fetch_openapi(args.base_url)
    endpoints = normalize(doc)
    outcomes = run(endpoints, args.base_url, claude_proposer(), ALLOWED_HOSTS)
    for o in outcomes:
        print(f"{o.status:10} {o.endpoint_id:22} attempts={o.attempts} call={o.call}")
        for e in o.gate_errors:
            print(f"{'':10} {e.field}: expected {e.expected}, observed {e.observed}")
        if o.status == "unresolved":
            print(f"{'':10} {o.last_error}")

    artifact = build_artifact(doc.get("info", {}).get("title", "unknown-api"), args.base_url, endpoints, outcomes)
    print(f"\nwrote {save_artifact(artifact, args.out)}")
    return 0


def cmd_replay(args) -> int:
    from verifier.replay import replay

    artifact = load_artifact(args.artifact)
    results = replay(artifact, ALLOWED_HOSTS)

    if args.json:
        print(json.dumps([r.model_dump(exclude_none=True) for r in results], indent=2))
    else:
        for r in results:
            code = r.status_code if r.status_code is not None else "-"
            print(f"{r.result:17} {r.id:22} {code}")
            for m in r.drift:
                print(f"{'':17} {m.field}: expected {m.expected}, observed {m.observed}")
            if r.result == "BUSINESS_OUTCOME":
                print(f"{'':17} {r.message}")
            if r.result == "ERROR":
                print(f"{'':17} step={r.step} expected={r.expected} observed={r.observed}")
        skipped = len(artifact.capabilities) - len(results)
        counts = {k: sum(r.result == k for r in results) for k in ("PASS", "BUSINESS_OUTCOME", "DRIFT", "ERROR")}
        print("\n" + "  ".join(f"{k}={v}" for k, v in counts.items()) + (f"  skipped(not verified)={skipped}" if skipped else ""))

    return 1 if any(r.result in ("DRIFT", "ERROR") for r in results) else 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="verifier")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="agent explores the API and writes the artifact")
    p_run.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p_run.add_argument("--out", type=Path, default=DEFAULT_PATH)
    p_run.set_defaults(func=cmd_run)

    p_replay = sub.add_parser("replay", help="rerun saved verified calls, no LLM")
    p_replay.add_argument("--artifact", type=Path, default=DEFAULT_PATH)
    p_replay.add_argument("--json", action="store_true", help="print structured JSON results")
    p_replay.set_defaults(func=cmd_replay)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
