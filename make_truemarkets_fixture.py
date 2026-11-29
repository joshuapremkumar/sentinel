"""Regenerate the deterministic paper-mode True Markets replay fixture.

This does NOT call True Markets. It drives the real ``LiveData`` / ``LiveAdapter``
code paths through an injected in-memory fake SDK client, so every cache key and
payload shape is exactly the one the production transport expects. The resulting
``fixtures/truemarkets_cache.json`` can then be replayed with ``--offline`` on a
machine with no credentials, SDK, or network.

Usage::

    python make_truemarkets_fixture.py

The fixture is paper-only: it carries UAT-shaped responses and no live keys.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import tempfile
import time

import tm_client
from adapter import LiveAdapter
from data import LiveData
from engine import approve_and_execute, run_advice

PATH = tm_client.DEFAULT_CACHE_PATH

# Deliberately NVDA-heavy so the demo shows concentration risk (mirrors MockData).
MIDS = {"NVDA": 130.0, "TSLA": 250.0, "AAPL": 210.0, "MSFT": 420.0,
        "GOOGL": 175.0, "SPY": 550.0, "BTC": 65_000.0, "ETH": 3_200.0,
        "SOL": 150.0, "USDC": 1.0}
UNITS = {"NVDA": 21.53846154, "TSLA": 0.8, "AAPL": 1.42857143,
         "MSFT": 0.59523810, "GOOGL": 1.14285714, "SPY": 0.27272727,
         "BTC": 0.02, "ETH": 0.203125, "SOL": 2.0, "USDC": 1_150.0}
IDIO = {"NVDA": 0.004, "TSLA": 0.005, "AAPL": 0.002, "MSFT": 0.002,
        "GOOGL": 0.003, "SPY": 0.001, "BTC": 0.003, "ETH": 0.004,
        "SOL": 0.006, "USDC": 0.0}
CANDLE_COUNT = 180


def _candles() -> dict[str, list[dict]]:
    """Correlated, deterministic close series ending exactly at MIDS[s]."""
    rng = random.Random(20261129)
    dates = []
    day = 87_000  # ordinal-like sortable token; replaced below with ISO dates
    import datetime
    start = datetime.date(2026, 1, 1)
    dates = [(start + datetime.timedelta(days=i)).isoformat() for i in range(CANDLE_COUNT)]
    common = [rng.gauss(0.0004, 0.016) for _ in range(CANDLE_COUNT - 1)]
    out: dict[str, list[dict]] = {}
    for sym, mid in MIDS.items():
        rets = [common[i] + rng.gauss(0, IDIO[sym]) for i in range(CANDLE_COUNT - 1)]
        level, path = 1.0, [1.0]
        for r in rets:
            level *= 1 + r
            path.append(level)
        scale = mid / path[-1]
        closes = [round(x * scale, 6) for x in path]
        rows = []
        for ts, close in zip(dates, closes):
            rows.append({"t": ts, "open": str(close), "high": str(round(close * 1.01, 6)),
                         "low": str(round(close * 0.99, 6)), "close": str(close)})
        out[sym] = rows
    return out


def _portfolio(candles) -> dict:
    balances = []
    total = 0.0
    for sym, units in UNITS.items():
        price = MIDS[sym]
        value = round(units * price, 4)
        total += value
        balances.append({
            "symbol": sym, "venue": "smart", "decimals": 8,
            "total": f"{units:.8f}", "available": f"{units:.8f}", "allocated": "0",
            "in_transit": "0", "stable": sym == "USDC", "tradeable": True,
            "price": f"{price:.6f}", "value": f"{value:.4f}",
        })
    return {"total_usd": f"{total:.4f}", "account_total_usd": f"{total:.4f}",
            "balances_usd": f"{total:.4f}", "cash_usd": f"{UNITS['USDC']:.4f}",
            "balances": balances, "positions": [], "strategies": {}, "incomplete": {}}


class _GatewayFake:
    def __init__(self, candles, portfolio):
        self.candles = candles
        self.portfolio = portfolio
        self.n = 0

    def get_portfolio(self, **kw):
        return json.loads(json.dumps(self.portfolio))

    def list_positions(self, **kw):
        return {"positions": []}

    def list_assets(self, **kw):
        return {"data": [{"id": f"asset-{s.lower()}", "symbol": s,
                          "tradeable": True} for s in MIDS]}

    def compute_quote(self, body=None, **kw):
        p = tm_client._plain(body if body is not None else kw)
        sym = str(p.get("base_asset", "")).upper()
        if sym not in MIDS:
            raise ValueError(f"unknown asset {sym}")
        mid = MIDS[sym]
        half = (1 if sym == "USDC" else 8) / 2 / 10_000
        side = str(p.get("side", "buy")).lower()
        px = mid * (1 + half) if side == "buy" else mid * (1 - half)
        return {"price": f"{px:.8f}", "fee": "0.10", "notional": p.get("qty", "100.0000"),
                "base_asset": sym, "quote_asset": p.get("quote_asset", "USDC"),
                "side": "buy" if side == "buy" else "sell"}

    def create_order(self, body=None, **kw):
        p = tm_client._plain(body if body is not None else kw)
        self.n += 1
        key = hashlib.sha1(json.dumps(p, sort_keys=True, default=str).encode()).hexdigest()[:12]
        return {"order_id": f"paper-{key}", "status": "initialized",
                "base_asset": p.get("base_asset"), "qty": p.get("qty"),
                "side": str(p.get("side")),
                "payloads": [{"payload": f"turnkey-payload-{key}"}]}

    def execute_order(self, id=None, body=None, **kw):
        return {"order_id": id, "status": "filled", "mode": "paper"}


class _MarketDataFake:
    def __init__(self, candles):
        self.candles = candles

    def get_candles(self, symbol, window=None, resolution=None, **kw):
        return {"symbol": symbol, "candles": self.candles[str(symbol).upper()]}


class _ClientFake:
    def __init__(self, candles, portfolio):
        self.gateway = _GatewayFake(candles, portfolio)
        self.marketdata = _MarketDataFake(candles)

    def sign_turnkey(self, payload=None, **kw):
        return f"sig-{hashlib.sha256(str(payload).encode()).hexdigest()[:16]}"


def main():
    # Never let an ambient offline flag redirect recording into replay.
    os.environ.pop("SENTINEL_OFFLINE", None)
    os.environ.pop("TM_OFFLINE", None)
    os.environ["TM_PAPER"] = "1"

    candles = _candles()
    portfolio = _portfolio(candles)
    gateway = tm_client.TMGateway(
        client_factory=lambda: _ClientFake(candles, portfolio),
        cache_file=str(PATH), retries=0, paper=True)
    data = LiveData(gateway=gateway)
    adapter = LiveAdapter(gateway=gateway)

    # Warm all read paths first: portfolio, positions, candles, snapshot quotes.
    h, p, hist = data.holdings(), data.prices(), data.history()
    for sym in h:
        adapter.snapshot(sym)
    gateway.healthcheck()
    gateway.call("gateway", "list_assets", {}, allow_stale=True, record=True)

    # Drive advice + every candidate plan through the real quote -> order ->
    # execute flow so all dynamic notionals are recorded too.
    result = run_advice(data=data, adapter=adapter)
    with tempfile.TemporaryDirectory() as d:
        for plan in result["plans"]:
            if not plan["trades"]:
                continue
            db = os.path.join(d, f"{plan['id']}.db")
            try:
                approve_and_execute(result, plan["id"], db,
                                    human_approval_ts=time.time())
            except Exception as exc:  # a blocked plan is fine; its quotes are cached
                print(f"  {plan['id']}: {type(exc).__name__}: {exc}")

    doc = tm_client._read_cache(PATH)
    print(f"Wrote {len(doc['entries'])} cached responses to {PATH}")
    for namespace in ("gateway", "marketdata", "sign"):
        ops = sorted({e["op"] for e in doc["entries"].values() if e["namespace"] == namespace})
        print(f"  {namespace}: {', '.join(ops)}")


if __name__ == "__main__":
    main()
