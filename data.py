"""Portfolio + price history.

``MockData`` is the seeded offline demo source. ``LiveData`` reads the True
Markets paper account through the SDK and returns *exactly* the schema that
``risk.py`` / ``planner.py`` consume::

    holdings() -> {symbol: units}
    prices()   -> {symbol: float usd}
    history()  -> {symbol: [float, ...]}   (equal length, close prices)

Live reads fail closed: missing/incomplete/null fields, stale position data,
leveraged positions, or short candle series raise rather than degrading into
partial data. Explicit offline replay uses the recorded JSON fixture cache.
"""
from __future__ import annotations

import os
from typing import Any

import tm_client
from tm_client import TMGateway, TMSchemaError, TMUnavailable

# symbol: (idiosyncratic daily vol, beta to a common market factor)
PARAMS = {
    "NVDA": (0.030, 1.3), "TSLA": (0.035, 1.4), "AAPL": (0.018, 1.0),
    "MSFT": (0.020, 1.0), "GOOGL": (0.022, 1.1), "SPY": (0.012, 0.9),
    "BTC": (0.025, 1.0), "ETH": (0.030, 1.2), "SOL": (0.040, 1.4),
    "USDC": (0.0002, 0.0),
}
START = {"NVDA": 130.0, "TSLA": 250.0, "AAPL": 210.0, "MSFT": 420.0,
         "GOOGL": 175.0, "SPY": 550.0, "BTC": 65000.0, "ETH": 3200.0,
         "SOL": 150.0, "USDC": 1.0}
# Multi-stock + crypto demo; NVDA is still the largest single position on purpose.
DEMO_USD = {"NVDA": 2800, "TSLA": 200, "AAPL": 300, "MSFT": 250,
            "GOOGL": 200, "SPY": 150, "BTC": 1300, "ETH": 650,
            "SOL": 300, "USDC": 1150}

SUPPORTED = tuple(PARAMS)
STABLE = "USDC"
MIN_CANDLES = 60


class MockData:
    def __init__(self, seed=7, days=180, usd=None):
        import random
        rng = random.Random(seed)
        self.hist = {s: [START[s]] for s in PARAMS}
        for _ in range(days):
            m = rng.gauss(0.0004, 0.018)
            for s, (vol, beta) in PARAMS.items():
                r = rng.gauss(0, vol) if s == "USDC" else beta * m + rng.gauss(0, vol * 0.6)
                self.hist[s].append(self.hist[s][-1] * (1 + r))
        self.usd = usd or DEMO_USD

    def history(self):
        return self.hist

    def prices(self):
        return {s: v[-1] for s, v in self.hist.items()}

    def holdings(self):
        p = self.prices()
        return {s: self.usd.get(s, 0) / p[s] for s in self.usd}


def _number(value: Any, field: str, *, positive: bool = False, allow_zero: bool = True) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise TMSchemaError(f"True Markets field {field!r} is not numeric: {value!r}") from exc
    if out != out or out in (float("inf"), float("-inf")):
        raise TMSchemaError(f"True Markets field {field!r} is not finite")
    if positive and out <= 0:
        raise TMSchemaError(f"True Markets field {field!r} must be positive")
    if not allow_zero and out == 0:
        raise TMSchemaError(f"True Markets field {field!r} must be non-zero")
    return out


class LiveData:
    """Read paper-account portfolio/history via the True Markets SDK."""

    def __init__(self, gateway: TMGateway | None = None, *, window: str | None = None,
                 resolution: str | None = None, cache_file: str | None = None):
        self.gateway = gateway or TMGateway(cache_file=cache_file)
        self.window = window or os.environ.get("TM_CANDLE_WINDOW", "180d")
        self.resolution = resolution or os.environ.get("TM_CANDLE_RESOLUTION", "1d")
        self._cache: dict[str, Any] = {}

    # ---- public schema -------------------------------------------------
    def holdings(self) -> dict[str, float]:
        return self._portfolio()[1]

    def prices(self) -> dict[str, float]:
        return self._prices()[0]

    def history(self) -> dict[str, list[float]]:
        prices, units = self._prices()
        symbols = [s for s in SUPPORTED if s in prices or s in units]
        if not symbols:
            raise TMSchemaError("no supported symbols in True Markets portfolio")
        series: dict[str, list[float]] = {}
        for sym in symbols:
            series[sym] = self._candles(sym)
        length = min(len(v) for v in series.values())
        if length < MIN_CANDLES:
            raise TMSchemaError(f"insufficient candle history ({length} < {MIN_CANDLES})")
        aligned = {s: v[-length:] for s, v in series.items()}
        if STABLE in aligned:
            aligned[STABLE] = [1.0] * length  # stablecoin pegged unit price
        self._cache["history"] = aligned
        self._cache["prices"] = {s: v[-1] for s, v in aligned.items()}
        return aligned

    # ---- internals -----------------------------------------------------
    def _portfolio(self) -> tuple[dict, dict[str, float]]:
        if "portfolio" in self._cache:
            return self._cache["portfolio"]
        resp = self.gateway.call("gateway", "get_portfolio", {}, allow_stale=False)
        if not resp.usable_for_positions:
            raise TMSchemaError("refusing stale/replayed portfolio snapshot (fail closed)")
        doc = resp.payload or {}
        if not isinstance(doc, dict):
            raise TMSchemaError("unexpected /portfolio response shape")
        incomplete = doc.get("incomplete") or {}
        if any(bool(v) for v in incomplete.values()) if isinstance(incomplete, dict) else bool(incomplete):
            raise TMSchemaError(f"portfolio is incomplete: {incomplete}")
        total = _number(doc.get("total_usd"), "total_usd", positive=True)
        balances = doc.get("balances") or []
        if not isinstance(balances, list) or not balances:
            raise TMSchemaError("/portfolio returned no balances")
        units: dict[str, float] = {}
        prices: dict[str, float] = {}
        valued = 0.0
        for row in balances:
            if not isinstance(row, dict):
                raise TMSchemaError("invalid balance row")
            sym = str(row.get("symbol", "")).upper()
            if sym not in SUPPORTED:
                continue
            allocated = _number(row.get("allocated", 0), f"{sym}.allocated") if row.get("allocated") else 0.0
            in_transit = _number(row.get("in_transit", 0), f"{sym}.in_transit") if row.get("in_transit") else 0.0
            if in_transit > 0:
                raise TMSchemaError(f"{sym} has in-transit funds; positions are temporarily ambiguous")
            units[sym] = units.get(sym, 0.0) + _number(row.get("total"), f"{sym}.total") - allocated
            value = row.get("value")
            if value is not None:
                valued += _number(value, f"{sym}.value")
            px = row.get("price")
            if px is not None and _number(px, f"{sym}.price", positive=True) > 0:
                prices[sym] = float(px)
        if not units:
            raise TMSchemaError("no supported asset balances in portfolio")
        if abs(valued - total) > max(1.0, 0.02 * total):
            raise TMSchemaError(
                f"portfolio valuation mismatch: balances ${valued:,.2f} vs reported ${total:,.2f}")

        # /positions is a cross-check: leverage/shorts are not modelled by risk.py.
        positions = self.gateway.call("gateway", "list_positions", {}, allow_stale=False)
        if not positions.usable_for_positions:
            raise TMSchemaError("refusing stale/replayed positions snapshot (fail closed)")
        for pos in (positions.payload or {}).get("positions", []) or []:
            sym = str(pos.get("symbol", "")).upper()
            if sym in SUPPORTED and _number(pos.get("size"), f"{sym}.position.size") > 0:
                raise TMSchemaError(
                    f"open leveraged position in {sym} is not supported by the cash-only risk model")
        out = ({"units": {s: v for s, v in units.items() if v > 0}, "prices": prices,
                "total_usd": total}, {s: v for s, v in units.items() if v > 0})
        self._cache["portfolio"] = out
        return out

    def _prices(self) -> tuple[dict[str, float], dict[str, float]]:
        if "prices" in self._cache:
            return self._cache["prices"], self.holdings()
        details, units = self._portfolio()
        prices = dict(details["prices"])
        if STABLE not in prices:
            prices[STABLE] = 1.0
        for sym in units:
            if sym not in prices:
                raise TMSchemaError(f"no trustworthy price for held asset {sym}")
        self._cache["prices"] = prices
        return prices, units

    def _candles(self, symbol: str) -> list[float]:
        key = f"candles:{symbol}"
        if key in self._cache:
            return self._cache[key]
        resp = self.gateway.call(
            "marketdata", "get_candles",
            {"symbol": symbol, "window": self.window, "resolution": self.resolution},
            allow_stale=True,  # historical candles may be replayed on rate limiting
        )
        doc = resp.payload or {}
        rows = doc.get("candles") if isinstance(doc, dict) else None
        if not isinstance(rows, list) or not rows:
            raise TMSchemaError(f"no candles returned for {symbol}")
        ordered = sorted(rows, key=lambda r: str(r.get("t", "")))
        closes = [_number(r.get("close"), f"{symbol}.close", positive=True) for r in ordered]
        if len(closes) < MIN_CANDLES:
            raise TMSchemaError(f"{symbol}: {len(closes)} candles, need >= {MIN_CANDLES}")
        self._cache[key] = closes
        return closes


def build_data(*, offline: bool = False, gateway: TMGateway | None = None,
               cache_file: str | None = None) -> Any:
    """Factory used by the engine/CLI. ``offline=True`` forces cached replay."""
    if offline:
        os.environ["SENTINEL_OFFLINE"] = "1"
    return LiveData(gateway=gateway, cache_file=cache_file)
