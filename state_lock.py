"""TOCTOU defence: hash the market/portfolio state backing a human approval.

The hash covers positions, quote mids, spreads and the snapshot timestamp.
Approvals expire after ``state_ttl_seconds`` (30s default) and are rejected if
a re-read of the quote has drifted by more than ``max_price_drift_bps``.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

DEFAULT_TTL = 30.0
DEFAULT_DRIFT_BPS = 25.0


def hash_prompt(*parts: Any) -> str:
    payload = json.dumps(parts, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def make_state(data: Any, adapter: Any, symbols: list[str] | None = None,
               now: float | None = None) -> dict:
    """Build a canonical state snapshot from data + adapter views.

    All calls are synchronous and must succeed; no partial state is returned.
    """
    holdings = data.holdings()
    prices = data.prices()
    syms = list(symbols or holdings.keys())
    quotes: dict[str, dict] = {}
    for sym in syms:
        snap = adapter.snapshot(sym)
        quotes[sym] = {
            "mid": float(snap.mid),
            "spread_bps": float(snap.spread_bps),
            "depth_usd": float(snap.depth_usd),
            "regime": snap.regime,
        }
    state = {
        "ts": float(now if now is not None else time.time()),
        "positions": {s: float(v) for s, v in holdings.items()},
        "prices": {s: float(prices[s]) for s in syms if s in prices},
        "quotes": quotes,
    }
    state["hash"] = hash_state(state)
    return state


def hash_state(state: dict) -> str:
    payload = {k: state[k] for k in ("ts", "positions", "prices", "quotes") if k in state}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def state_age(state: dict | None, now: float | None = None) -> float:
    """Age of a snapshot; raw orders without one have no TOCTOU state."""
    if not isinstance(state, dict):
        return 0.0
    try:
        ts = float(state.get("ts", 0.0))
    except (TypeError, ValueError):
        return float("inf")
    return max(0.0, (time.time() if now is None else now) - ts)


def verify_state(expected_hash: str | None, state: dict | None, cfg: dict,
                 now: float | None = None) -> list[str]:
    """Return a list of failure reasons (empty means the approval is valid)."""
    reasons: list[str] = []
    if not expected_hash or not isinstance(state, dict):
        return ["state_hash_missing"]
    if hash_state(state) != expected_hash:
        reasons.append("state_hash_mismatch")
    ttl = float(cfg.get("state_ttl_seconds", DEFAULT_TTL))
    if state_age(state, now) > ttl:
        reasons.append("state_expired")
    if not state.get("positions") or not state.get("quotes"):
        reasons.append("state_incomplete")
    return reasons


def quote_drift_bps(state: dict | None, symbol: str, live_mid: float) -> float:
    if not state:
        return 0.0
    prior = (state.get("quotes", {}).get(symbol) or {}).get("mid")
    if not prior:
        return float("inf")
    return abs(float(live_mid) - float(prior)) / float(prior) * 10_000.0


def enforce_drift(state: dict | None, symbol: str, live_mid: float, cfg: dict) -> list[str]:
    tol = float(cfg.get("max_price_drift_bps", DEFAULT_DRIFT_BPS))
    drift = quote_drift_bps(state, symbol, live_mid)
    return [f"price_drift_{drift:.0f}bps_exceeds_{tol:.0f}bps"] if drift > tol else []
