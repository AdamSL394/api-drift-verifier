"""URL building shared by the agent and replay (replay must not import the agent/LLM code)."""

from urllib.parse import quote


def build_url(base_url: str, path: str, path_params: dict[str, str]) -> str:
    # quote(safe="") so a value like "../admin" stays inside its path segment.
    return base_url.rstrip("/") + path.format(**{k: quote(v, safe="") for k, v in path_params.items()})
