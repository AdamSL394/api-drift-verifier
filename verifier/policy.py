"""Policy check: decides whether a call may be made at all. Plain code, no LLM.

Rules (reject otherwise):
  - method is allowed (GET only by default)
  - scheme is http or https
  - host is exactly on the allowlist (parsed, so 127.0.0.1@evil.com is evil.com)
  - no more than max_calls allowed calls per run
"""

import httpx


class PolicyViolation(Exception):
    pass


class Policy:
    def __init__(self, allowed_hosts, allowed_methods=("GET",), max_calls=20):
        self.allowed_hosts = set(allowed_hosts)
        self.allowed_methods = {m.upper() for m in allowed_methods}
        self.max_calls = max_calls
        self.calls_made = 0

    def check(self, method: str, url: str) -> None:
        """Raise PolicyViolation, or count the call against the budget and return."""
        method = method.upper()
        if method not in self.allowed_methods:
            raise PolicyViolation(f"method {method} not allowed (allowed: {sorted(self.allowed_methods)})")

        parsed = httpx.URL(url)
        if parsed.scheme not in ("http", "https"):
            raise PolicyViolation(f"scheme {parsed.scheme!r} not allowed")
        if parsed.host not in self.allowed_hosts:
            raise PolicyViolation(f"host {parsed.host!r} not in allowlist")

        if self.calls_made >= self.max_calls:
            raise PolicyViolation(f"call cap of {self.max_calls} reached")
        self.calls_made += 1
