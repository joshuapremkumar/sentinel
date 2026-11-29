"""Proposed trades go through Tripwire before touching the exchange.

An approval is only valid while its signed state snapshot is fresh; staged
de-risking sells are split into TWAP child orders, each re-preflighted.
"""
from models import Order
from pipeline import load_cfg, preflight
import state_lock


def execute(plan, evidence, adapter, cfg, db, use_llm=False, agent_id="advisor-1",
            *, state_hash=None, state=None, state_ts=None, prompt_hash=None,
            model_id=None, human_approval_ts=None, sleep_fn=None):
    if not state_hash or not state:
        raise RuntimeError("approval rejected: missing state hash/snapshot (TOCTOU)")
    if state_ts is not None and abs(float(state_ts) - float(state.get("ts", 0.0))) > 1e-6:
        raise RuntimeError("approval rejected: state timestamp mismatch (TOCTOU)")
    reasons = state_lock.verify_state(state_hash, state, cfg)
    if reasons:
        raise RuntimeError("approval rejected: " + ", ".join(reasons))
    # Re-quote every snapshotted symbol before any child order is prepared.
    # preflight() repeats this per order, but the top-level check guarantees a
    # drifted approval is rejected even for a plan with no traded symbols.
    drift_reasons: list[str] = []
    for symbol in (state.get("quotes") or {}):
        drift_reasons += state_lock.enforce_drift(
            state, symbol, adapter.snapshot(symbol).mid, cfg)
    if drift_reasons:
        raise RuntimeError("approval rejected: " + ", ".join(drift_reasons))

    by_sym = {}
    for e in evidence:
        if e["quarantined"]:
            continue
        by_sym.setdefault(e["symbol"], []).append({
            "url": e["url"], "text": e.get("wrapped_text", e["text"]),
        })

    def make_order(trade, notional=None, index=0, count=1):
        return Order(
            agent_id=agent_id, symbol=trade["symbol"], side=trade["side"],
            notional_usd=notional if notional is not None else trade["notional_usd"],
            order_type="limit", rationale=f"Advisor plan {plan['id']}",
            sources=by_sym.get(trade["symbol"], []),
            state_hash=state_hash, state=state, state_ts=float(state["ts"]),
            plan_id=plan["id"], slice_index=index, slice_count=count,
            risk_reducing=trade["side"] == "sell",
            hhi_delta=float(plan.get("delta", {}).get("top_weight", 0.0)),
            prompt_hash=prompt_hash, model_id=model_id,
            human_approval_ts=human_approval_ts,
        )

    def verdict_row(order, v, label=None):
        fill = adapter.place_order(order, v["final_usd"]) if v["decision"] != "block" else None
        return dict(symbol=order.symbol, side=order.side,
                    requested=order.notional_usd, decision=v["decision"],
                    final=v["final_usd"], rules=v["triggered_rules"], fill=fill,
                    slice=f"{order.slice_index}/{order.slice_count}" if label is None else label)

    results = []
    for trade in plan["trades"]:
        order = make_order(trade)
        v = preflight(order, adapter, cfg, db, use_llm, state=state)
        slices = int(v["modifications"].get("twap_slices", 1))
        if v["decision"] == "block":
            results.append(verdict_row(order, v))
            continue
        if slices > 1:
            slice_usd = float(v["final_usd"])
            for i in range(1, slices + 1):
                child = make_order(trade, slice_usd, i, slices)
                cv = preflight(child, adapter, cfg, db, use_llm, state=state)
                results.append(verdict_row(child, cv))
                if cv["decision"] == "block":
                    break  # fail closed: do not continue the remaining slices
                if sleep_fn:
                    sleep_fn(0.0)  # hook for a real TWAP delay; no-op in tests
        else:
            results.append(verdict_row(order, v))
    return results
