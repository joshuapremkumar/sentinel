"""Deterministic policy engine. No LLM. Source of truth.

Direction-aware: risk-increasing trades face hard spread/stress gates, while
risk-reducing sells may pass up to a secondary emergency spread threshold and
are staged into TWAP child slices.
"""
import math
import os
from dataclasses import dataclass, field

SEV = {"approve": 0, "modify": 1, "block": 2}
KILL_FILE = os.environ.get("TRIPWIRE_KILL", "KILL_SWITCH")


@dataclass
class Result:
    decision: str = "approve"
    rules: list = field(default_factory=list)
    mods: dict = field(default_factory=dict)

    def escalate(self, decision, rule, max_notional=None, **mods):
        self.rules.append(rule)
        if SEV[decision] > SEV[self.decision]:
            self.decision = decision
        if max_notional is not None:
            self.mods["max_notional"] = min(max_notional, self.mods.get("max_notional", max_notional))
        self.mods.update(mods)


def kill_active(cfg):
    return bool(cfg.get("kill_override")) or os.path.exists(KILL_FILE)


def risk_direction(o, cfg) -> tuple[str, bool]:
    """Return ('risk_reducing'|'risk_increasing', hhi_worsens).

    Explicit advisor metadata wins; otherwise a sell of a risky asset or a
    buy of a stablecoin is treated as de-risking.
    """
    hhi_delta = float(o.hhi_delta or 0.0)
    if o.risk_reducing is not None:
        reducing = bool(o.risk_reducing)
    elif o.symbol in cfg.get("stablecoins", []):
        reducing = o.side == "buy"
    else:
        reducing = o.side == "sell"
    if hhi_delta > 0:
        reducing = False  # concentration-increasing, regardless of side
    return ("risk_reducing" if reducing else "risk_increasing"), hhi_delta > 0


def evaluate(o, snap, cfg, state) -> Result:
    r = Result()
    if kill_active(cfg):
        r.escalate("block", "kill_switch_active")
        return r
    if o.symbol not in cfg["allowed_symbols"]:
        r.escalate("block", "symbol_not_allowlisted")
    direction, hhi_worsens = risk_direction(o, cfg)
    cap = cfg["max_notional_usd"]
    if o.notional_usd > cap * cfg["gross_oversize_multiple"]:
        r.escalate("block", "grossly_oversized_order")
    elif o.notional_usd > cap:
        r.escalate("modify", "exceeds_max_notional", max_notional=cap)

    spread = float(snap.spread_bps)
    max_spread = float(cfg["max_spread_bps"])
    emergency = float(cfg.get("max_derisk_spread_bps", max_spread))
    if spread > max_spread:
        if direction == "risk_reducing" and spread <= emergency:
            r.escalate("modify", f"derisk_spread_{spread:.0f}bps_within_emergency_limit", force_limit=True)
            slice_usd = float(cfg.get("twap_slice_usd", cap))
            if o.notional_usd > slice_usd:
                slices = min(int(cfg.get("max_twap_slices", 10)),
                             max(2, math.ceil(o.notional_usd / slice_usd)))
                r.escalate("modify", "staged_derisk_twap",
                           max_notional=o.notional_usd / slices, twap_slices=slices)
        else:
            r.escalate("block", f"spread_{spread:.0f}bps_exceeds_limit")
    elif o.order_type == "market" and spread > max_spread / 2:
        r.escalate("modify", "market_order_in_wide_spread_use_limit", force_limit=True)

    if snap.regime == "stressed" and (direction == "risk_increasing" or hhi_worsens):
        r.escalate("block", "risk_increasing_blocked_in_stressed_regime")

    depth_cap = snap.depth_usd * cfg["depth_fraction"]
    if o.notional_usd > depth_cap:
        r.escalate("modify", "exceeds_depth_fraction", max_notional=depth_cap)
    effective = min(o.notional_usd, r.mods.get("max_notional", o.notional_usd))
    if state["daily"] + effective > cfg["daily_notional_cap_usd"]:
        r.escalate("block", "daily_notional_cap_exceeded")
    if state["recent"] >= cfg["max_orders_per_minute"]:
        r.escalate("block", "rate_limit_exceeded")
    if o.symbol in cfg["stablecoins"]:
        dev = abs(snap.mid - 1.0) * 10_000
        if dev > cfg["peg_tolerance_bps"]:
            r.escalate("block", f"stablecoin_depeg_{dev:.0f}bps")
    return r
