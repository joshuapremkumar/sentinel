"""Python generates candidate plans and their metrics. The LLM only chooses/explains.

Execution frictions (venue fees, half-spread, slippage/depth drag) are charged
to every plan. Plans whose cost exceeds their expected risk-adjusted benefit
are marked as churn and penalised by the advisor.
"""
import risk

STABLE = "USDC"
TARGETS = {
    "conservative": {"NVDA": .06, "TSLA": .01, "AAPL": .05, "MSFT": .05,
                     "GOOGL": .04, "SPY": .04, "BTC": .10, "ETH": .05,
                     "SOL": 0, "USDC": .60},
    "balanced":     {"NVDA": .10, "TSLA": .02, "AAPL": .08, "MSFT": .07,
                     "GOOGL": .06, "SPY": .07, "BTC": .18, "ETH": .08,
                     "SOL": .03, "USDC": .31},
    "aggressive":   {"NVDA": .15, "TSLA": .03, "AAPL": .10, "MSFT": .09,
                     "GOOGL": .07, "SPY": .08, "BTC": .22, "ETH": .10,
                     "SOL": .06, "USDC": .10},
}
FEE_BPS = 10          # venue + platform fee assumption
BASE_SLIPPAGE_BPS = 3 # paper default; depth impact added per trade
COST_AVERSION = 2.0   # a dollar of cost must buy >2 dollars of tail-risk cut
CHURN_MAX_COST_BPS = 75
CHURN_PENALTY_USD = 500
MIN_TRADE = 50


def _trades(vals, target_usd):
    out = []
    for s, tgt in target_usd.items():
        if s == STABLE:
            continue
        diff = tgt - vals.get(s, 0)
        if abs(diff) >= MIN_TRADE:
            out.append(dict(symbol=s, side="buy" if diff > 0 else "sell", notional_usd=round(abs(diff), 2)))
    return sorted(out, key=lambda t: t["side"] != "sell")  # sells first


def _cost_breakdown(trades, adapter, portfolio_usd=1.0):
    """Estimated execution friction in USD and bps of portfolio notional."""
    out = {"venue_fee_usd": 0.0, "spread_usd": 0.0, "slippage_usd": 0.0,
           "total_usd": 0.0, "total_bps": 0.0}
    for t in trades:
        n = t["notional_usd"]
        snap = adapter.snapshot(t["symbol"])
        spread_bps = max(0.0, float(snap.spread_bps))
        depth = max(1.0, float(snap.depth_usd))
        slip_bps = BASE_SLIPPAGE_BPS + min(100.0, n / depth * 10_000.0 * 0.10)
        out["venue_fee_usd"] += n * FEE_BPS / 1e4
        out["spread_usd"] += n * spread_bps / 2 / 1e4
        out["slippage_usd"] += n * slip_bps / 1e4
    out["total_usd"] = out["venue_fee_usd"] + out["spread_usd"] + out["slippage_usd"]
    out["total_bps"] = out["total_usd"] / max(portfolio_usd, 1.0) * 1e4
    return out


def _cost(trades, adapter, portfolio_usd=1.0):
    return _cost_breakdown(trades, adapter, portfolio_usd)["total_usd"]


def _apply(h, p, trades, cost):
    v = risk.values(h, p)
    cash = v.get(STABLE, 0)
    for t in trades:
        sgn = 1 if t["side"] == "buy" else -1
        v[t["symbol"]] = v.get(t["symbol"], 0) + sgn * t["notional_usd"]
        cash -= sgn * t["notional_usd"]
    v[STABLE] = cash - cost
    return {s: max(v.get(s, 0), 0) / p[s] for s in p}


def build_plans(h, p, hist, profile, adapter):
    vals, tot = risk.values(h, p), risk.total(h, p)
    w = {s: vals[s] / tot for s in vals}
    target = TARGETS[profile]

    def to_usd(wt): return {s: wt.get(s, 0) * tot for s in p}

    trim = dict(w)
    for s in w:
        if s != STABLE and w[s] > 0.30:
            trim[STABLE] += w[s] - 0.30
            trim[s] = 0.30
    derisk = {s: (w[s] * 0.7 if s != STABLE else 0) for s in w}
    derisk[STABLE] = 1 - sum(v for s, v in derisk.items() if s != STABLE)
    specs = [
        ("HOLD", "Hold", "Do nothing.", {}),
        ("TRIM", "Trim concentration", "Cap any single risk asset at 30% and move the excess to USDC.", trim),
        ("DERISK", "De-risk 30%", "Cut every risk asset by 30% into USDC.", derisk),
        ("REBALANCE", f"Rebalance to {profile} target", f"Move to the {profile} target mix.", target),
    ]
    plans, seen = [], set()
    before = risk.metrics(h, p, hist)
    base_cvar = before["cvar95_cornish_fisher_usd"]
    for pid, name, desc, wt in specs:
        trades = [] if pid == "HOLD" else _trades(vals, to_usd(wt))
        key = tuple((t["symbol"], t["side"], round(t["notional_usd"])) for t in trades)
        if key in seen:
            continue
        seen.add(key)
        breakdown = _cost_breakdown(trades, adapter, tot)
        cost = breakdown["total_usd"]
        h2 = _apply(h, p, trades, cost)
        m = risk.metrics(h2, p, hist)
        dist = sum(abs(m["weights"].get(s, 0) - target.get(s, 0)) for s in p) / 2 * tot
        cvar_cut = base_cvar - m["cvar95_cornish_fisher_usd"]
        benefit = cvar_cut - COST_AVERSION * cost
        churn = bool(trades) and (breakdown["total_bps"] > CHURN_MAX_COST_BPS or benefit <= 0)
        net_per_bps = cvar_cut / max(breakdown["total_bps"], 1e-9) if cost > 0 else 0.0
        plans.append(dict(
            id=pid, name=name, description=desc, trades=trades, cost_usd=cost,
            dist_to_target_usd=dist, metrics=m,
            delta=dict(worst_stress_usd=m["worst_stress_usd"] - before["worst_stress_usd"],
                       var95_1d_usd=m["var95_1d_usd"] - before["var95_1d_usd"],
                       cvar95_cornish_fisher_usd=m["cvar95_cornish_fisher_usd"] - base_cvar,
                       cvar95_historical_usd=m["cvar95_historical_usd"] - before["cvar95_historical_usd"],
                       top_weight=m["top_weight"] - before["top_weight"]),
            # --- execution frictions / churn controls ---
            cost_breakdown=breakdown, transaction_cost_bps=breakdown["total_bps"],
            net_risk_reduction_per_bps=net_per_bps,
            expected_risk_adjusted_benefit_usd=benefit,
            is_churn=churn,
            score_penalty_usd=cost + (CHURN_PENALTY_USD if churn else 0.0),
        ))
    return plans
