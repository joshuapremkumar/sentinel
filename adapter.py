"""Exchange adapter.

``MockAdapter`` works offline. ``LiveAdapter`` wraps the True Markets Python
SDK in PAPER mode only and follows quote -> order -> execute. It never falls
back to a market order or a mock fill when an API call fails.
"""
from __future__ import annotations

import os
from typing import Any

from models import Order, Snapshot
from tm_client import (TMError, TMGateway, TMPaperViolation, TMStaleQuote,
                       TMUnavailable, paper_base_url)

REGIMES = {  # spread_bps, depth_usd, mid override
    "normal": (8, 50_000, None),
    "after_hours": (35, 8_000, None),
    "thin": (15, 1_500, None),
    "stressed": (120, 3_000, None),
    "depeg": (90, 20_000, 0.94),
}
PRICES = {"NVDA": 130.0, "TSLA": 250.0, "AAPL": 210.0, "MSFT": 420.0,
          "GOOGL": 175.0, "SPY": 550.0, "BTC": 65_000.0, "ETH": 3_200.0,
          "SOL": 150.0, "USDC": 1.0, "XYZ": 0.02}
QUOTE_NOTIONAL = 100.0  # paper probe size used to infer spread from two quotes


class MockAdapter:
    def __init__(self, regime="normal"):
        self.regime = regime
        self.executed = []

    def snapshot(self, symbol) -> Snapshot:
        spread, depth, mid = REGIMES[self.regime]
        return Snapshot(symbol=symbol, mid=mid if (mid and symbol == "USDC") else PRICES.get(symbol, 1.0),
                        spread_bps=spread, depth_usd=depth, regime=self.regime)

    def place_order(self, order, notional):
        self.executed.append((order.symbol, order.side, notional))
        return {"status": "filled(mock)", "notional": notional, "mode": "mock"}

    def healthcheck(self) -> dict:
        return {"ok": True, "mode": "mock", "regime": self.regime}


def _model(name: str, **kwargs) -> Any:
    """Build an SDK-generated request model when installed; dicts work with fakes."""
    try:
        from truemarkets._generated.gateway import models as m  # type: ignore
    except ImportError:
        return kwargs
    cls = getattr(m, name, None)
    if cls is None:
        return kwargs
    try:
        return cls(**kwargs)
    except Exception:
        return kwargs


def _enum(name: str, value: str) -> Any:
    try:
        from truemarkets._generated.gateway import models as m  # type: ignore
    except ImportError:
        return value
    cls = getattr(m, name, None)
    if cls is not None:
        member = getattr(cls, value.upper(), None)
        if member is not None:
            return member
    return value


class LiveAdapter:
    """True Markets paper adapter with cached replay and fail-closed orders."""

    def __init__(self, gateway: TMGateway | None = None, *, cache_file: str | None = None):
        paper_base_url()  # no construction without a paper configuration
        self.gateway = gateway or TMGateway(cache_file=cache_file)
        self.executed: list[tuple[str, str, float]] = []
        self._assets: dict[str, str] = {}

    # ---- market state --------------------------------------------------
    def asset_id(self, symbol: str) -> str:
        if symbol not in self._assets:
            resp = self.gateway.call("gateway", "list_assets", {}, allow_stale=True, max_age=300)
            rows = resp.payload.get("data", []) if isinstance(resp.payload, dict) else []
            for row in rows:
                sym = str(row.get("symbol", "")).upper()
                if sym and sym not in self._assets:
                    self._assets[sym] = str(row.get("id", ""))
            if not self._assets.get(symbol):
                raise TMUnavailable(f"no True Markets asset listing for {symbol}")
        return self._assets[symbol]

    def _quote(self, symbol: str, side: str, notional: float, *, allow_stale: bool = True) -> dict:
        params = {"body": _model(
            "QuoteRequest", base_asset=symbol, quote_asset="USDC",
            qty=f"{max(notional, 1.0):.4f}",
            qty_unit=_enum("QuoteRequestQtyUnit", "quote"),
            side=_enum("OrderSide", side))}
        resp = self.gateway.call("gateway", "compute_quote", params,
                                 allow_stale=allow_stale, max_age=30)
        q = resp.payload or {}
        if not isinstance(q, dict) or not q.get("price"):
            raise TMUnavailable(f"no True Markets quote for {symbol}/{side}")
        try:
            return {"price": float(q["price"]), "fee": float(q.get("fee", 0.0)),
                    "notional": float(q.get("notional", notional)), "raw": q}
        except (TypeError, ValueError) as exc:
            raise TMUnavailable(f"invalid quote payload for {symbol}: {q}") from exc

    def snapshot(self, symbol: str) -> Snapshot:
        buy = self._quote(symbol, "buy", QUOTE_NOTIONAL)
        sell = self._quote(symbol, "sell", QUOTE_NOTIONAL)
        mid = (buy["price"] + sell["price"]) / 2.0
        if mid <= 0:
            raise TMUnavailable(f"non-positive mid for {symbol}")
        spread_bps = abs(buy["price"] - sell["price"]) / mid * 10_000.0
        depth = float(os.environ.get("TM_ASSUMED_DEPTH_USD", "50000"))
        regime = os.environ.get("TM_REGIME", "paper")
        return Snapshot(symbol=symbol, mid=mid, spread_bps=spread_bps,
                        depth_usd=depth, regime=regime)

    # ---- order flow ----------------------------------------------------
    def place_order(self, order: Order, notional: float) -> dict:
        paper_base_url()
        if notional <= 0:
            raise TMUnavailable("refusing non-positive order notional")
        # Re-quote immediately before creating the order: the quote is the
        # TOCTOU check and the source for base quantity.
        quote = self._quote(order.symbol, order.side, notional, allow_stale=False)
        mid = quote["price"]
        if order.side == "buy":
            qty, unit = f"{notional:.4f}", "quote"
        else:
            qty, unit = f"{max(notional / mid, 0.0):.8f}", "base"
        create: dict[str, Any] = {
            "base_asset": order.symbol,
            "qty": qty,
            "qty_unit": _enum("CreateOrderRequestQtyUnit", unit),
            "side": _enum("OrderSide", order.side),
            "type_": _enum("OrderType", "market"),
            "venue": _enum("CreateOrderRequestVenue", "smart"),
        }
        if order.order_type == "limit" and order.limit_price:
            create["type_"] = _enum("OrderType", "limit")
            create["price"] = f"{float(order.limit_price):.6f}"
            create["qty_unit"] = _enum("CreateOrderRequestQtyUnit", "base")
            create["qty"] = f"{max(notional / float(order.limit_price), 0.0):.8f}"
        created = self.gateway.call("gateway", "create_order",
                                    {"body": _model("CreateOrderRequest", **create)},
                                    allow_stale=False)
        doc = created.payload or {}
        order_id = str(doc.get("order_id", "")) if isinstance(doc, dict) else ""
        if not order_id:
            issues = (doc.get("quote") or {}).get("issues") if isinstance(doc, dict) else None
            raise TMUnavailable(f"no order created for {order.symbol}: {issues}")
        status = doc.get("status", "initialized") if isinstance(doc, dict) else "initialized"
        payloads = doc.get("payloads") or [] if isinstance(doc, dict) else []
        if payloads:
            try:
                stamps = [self.gateway.call("sign", "sign_turnkey",
                                            {"payload": p["payload"]}, allow_stale=False).payload
                          for p in payloads]
                body = _model("ExecuteOrderRequest", signatures=stamps,
                              auth_type=_enum("SigningMethod", "api_key"))
                done = self.gateway.call("gateway", "execute_order",
                                         {"id": order_id, "body": body}, allow_stale=False)
                status = (done.payload or {}).get("status", status)
            except TMStaleQuote:
                raise  # never retry an expired quote
        if status in ("failed", "canceled"):
            raise TMUnavailable(f"paper order {order_id} ended in status={status}")
        self.executed.append((order.symbol, order.side, notional))
        return {"status": status, "notional": notional, "order_id": order_id,
                "fee_usd": quote["fee"], "mid": mid, "mode": "paper",
                "base_url": paper_base_url()}

    def healthcheck(self) -> dict:
        return self.gateway.healthcheck()


def build_adapter(*, offline: bool = False, gateway: TMGateway | None = None,
                  cache_file: str | None = None, regime: str | None = None) -> Any:
    """Factory used by the engine/CLI. ``offline=True`` forces cached replay."""
    if offline:
        os.environ["SENTINEL_OFFLINE"] = "1"
    if offline or os.environ.get("TM_LIVE", "0") in ("1", "true", "yes", "on"):
        return LiveAdapter(gateway=gateway, cache_file=cache_file)
    return MockAdapter(regime or os.environ.get("TM_REGIME", "normal"))
