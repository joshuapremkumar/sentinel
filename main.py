"""FastAPI service: uvicorn main:app --reload

Headers: ``X-Sentinel-Key`` on all control/data endpoints; ``X-Request-ID``
is accepted or generated and echoed on every response and log line.
"""
import hmac
import json
import logging
import os
import time
import uuid

from dotenv import load_dotenv

load_dotenv()  # Load .env before DB / API key / LLM configuration is read.

from fastapi import Depends, FastAPI, Header, HTTPException, Request

import audit, policy
from adapter import MockAdapter, LiveAdapter
from models import Order
from pipeline import load_cfg, preflight

DB = os.environ.get("TRIPWIRE_DB", "tripwire.db")
API_KEY = os.environ.get("SENTINEL_API_KEY")
USE_LLM = bool(os.environ.get("OPENAI_API_KEY")) and os.environ.get("TRIPWIRE_LLM", "1") == "1"

logger = logging.getLogger("sentinel")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler()

    class _JSONFormatter(logging.Formatter):
        def format(self, record):
            base = {"ts": record.created, "level": record.levelname, "message": record.getMessage()}
            if isinstance(record.msg, dict):
                base = {**base, **record.msg}
            return json.dumps(base, default=str)

    _handler.setFormatter(_JSONFormatter())
    logger.addHandler(_handler)

app = FastAPI(title="Tripwire")
cfg = load_cfg()


def require_key(x_sentinel_key: str | None = Header(default=None, alias="X-Sentinel-Key")) -> None:
    if not API_KEY:
        raise HTTPException(status_code=503, detail="SENTINEL_API_KEY is not configured")
    if not x_sentinel_key or not hmac.compare_digest(x_sentinel_key, API_KEY):
        raise HTTPException(status_code=401, detail="invalid X-Sentinel-Key")


@app.middleware("http")
async def request_context(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    logger.info({"request_id": rid, "method": request.method, "path": request.url.path,
                 "status": response.status_code, "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
    return response


def adapter():
    if os.environ.get("TRIPWIRE_LIVE") == "1":
        return LiveAdapter()
    return MockAdapter(os.environ.get("TRIPWIRE_REGIME", "normal"))


@app.get("/v1/health")
def health():
    """Unauthenticated liveness: DB integrity, kill switch, venue connectivity."""
    chain_ok = audit.verify_chain(DB)
    kill = policy.kill_active(cfg)
    venue = adapter().healthcheck()
    ok = chain_ok and not kill and bool(venue.get("ok"))
    return {"status": "ok" if ok else "degraded", "chain_ok": chain_ok,
            "kill_switch": kill, "true_markets": venue, "policy_version": cfg["version"]}


@app.post("/v1/preflight", dependencies=[Depends(require_key)])
def pre(order: Order, execute: bool = False):
    a = adapter()
    v = preflight(order, a, cfg, DB, USE_LLM)
    if execute and v["decision"] in ("approve", "modify"):
        v["execution"] = a.place_order(order, v["final_usd"])
    return v


@app.post("/v1/kill", dependencies=[Depends(require_key)])
def kill():
    with open(policy.KILL_FILE, "w") as f:
        f.write("1")
    return {"kill": True}


@app.delete("/v1/kill", dependencies=[Depends(require_key)])
def unkill():
    if os.path.exists(policy.KILL_FILE):
        os.remove(policy.KILL_FILE)
    return {"kill": False}


@app.get("/v1/audit", dependencies=[Depends(require_key)])
def get_audit():
    return {"chain_ok": audit.verify_chain(DB),
            "rows": [dict(zip(["id", "ts", "agent", "symbol", "requested", "final",
                               "decision", "payload", "hash"], r)) for r in audit.rows(DB)]}
