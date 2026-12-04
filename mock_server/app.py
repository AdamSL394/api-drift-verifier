"""Mock members API.

The OpenAPI doc at /openapi.json always describes the documented contract.
With DRIFT=1 the real responses diverge from it on purpose:
  - `balance` becomes a string instead of a number
  - member `name` is renamed to `full_name`
"""

import logging
import os

from fastapi import FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from mock_server.data import ACCOUNTS, MEMBERS

log = logging.getLogger("mock_server")

app = FastAPI(title="mock-members-api", version="1.0.0")


# ---- Documented contract ---------------------------------------------------

class Member(BaseModel):
    id: str
    name: str
    email: str
    balance: float
    status: str


class AccountBalance(BaseModel):
    account_id: str
    member_id: str
    balance: float
    currency: str


class Error(BaseModel):
    detail: str


# ---- Drift -------------------------------------------------------------------

def drift_on() -> bool:
    # Read per request so the docs never change, only the behaviour.
    return os.getenv("DRIFT") == "1"


def apply_drift(record: dict) -> dict:
    if not drift_on():
        return record
    out = dict(record)
    out["balance"] = str(out["balance"])
    if "name" in out:
        out["full_name"] = out.pop("name")
    return out


# ---- Endpoints ---------------------------------------------------------------
# Handlers return JSONResponse directly so FastAPI does not coerce drifted
# bodies back into the documented model. The response_model still documents it.

@app.get(
    "/members/{member_id}",
    operation_id="get_member",
    response_model=Member,
    responses={404: {"model": Error, "description": "Member not found"}},
)
def get_member(member_id: str = Path(examples=["12345"])):
    member = MEMBERS.get(member_id)
    if member is None:
        raise HTTPException(status_code=404, detail="member not found")
    return JSONResponse(apply_drift(member))


@app.get("/members", operation_id="search_members", response_model=list[Member])
def search_members(query: str = Query(..., min_length=1, description="Case-insensitive name search", examples=["Ada"])):
    q = query.lower()
    matches = [apply_drift(m) for m in MEMBERS.values() if q in m["name"].lower()]
    return JSONResponse(matches)


@app.get(
    "/accounts/{account_id}/balance",
    operation_id="get_account_balance",
    response_model=AccountBalance,
    responses={404: {"model": Error, "description": "Account not found"}},
)
def get_account_balance(account_id: str = Path(examples=["ACC-001"])):
    account = ACCOUNTS.get(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="account not found")
    return JSONResponse(apply_drift(account))


# ---- Keep-alive --------------------------------------------------------------

@app.get("/health", include_in_schema=False)
def health():
    """Liveness probe. Hidden from the OpenAPI doc so the agent never sees it."""
    return {"status": "ok", "drift": drift_on()}


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    """Turn any unexpected error into a JSON 500 instead of a dropped connection.
    Logs only method, path and exception type: no headers, query values, or bodies."""
    log.error("unhandled %s on %s %s", type(exc).__name__, request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "internal server error"})
