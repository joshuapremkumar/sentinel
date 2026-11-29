"""Pre-trade firewall pipeline: TOCTOU -> policy -> taint -> quarantined LLM -> audit."""
import yaml
import audit, policy as P, state_lock, taint, reasoner


def load_cfg(path="policy.yaml"):
    with open(path) as f:
        return yaml.safe_load(f)


def _verdict(order, adapter, cfg, db, res, snap, llm, state, state_reasons,
             drift_reasons, state_age, use_llm):
    final = 0.0 if res.decision == "block" else min(
        order.notional_usd, res.mods.get("max_notional", order.notional_usd))
    if res.decision == "modify" and final == order.notional_usd and not res.mods.get("force_limit") \
            and not res.mods.get("twap_slices"):
        res.decision = "approve"
    verdict = {
        "decision": res.decision, "agent_id": order.agent_id, "symbol": order.symbol,
        "side": order.side, "requested_usd": order.notional_usd, "final_usd": final,
        "modifications": res.mods, "triggered_rules": res.rules, "llm": llm,
        "market": snap.model_dump(), "policy_version": cfg["version"],
        "order": order.model_dump(),
        "direction": P.risk_direction(order, cfg)[0],
        "state_verified": not state_reasons and not drift_reasons,
        "state_age_s": state_age,
        "toctou_reasons": state_reasons + drift_reasons,
        "llm_enabled": bool(use_llm),
    }
    verdict["audit_id"], verdict["audit_hash"] = audit.append(
        db, verdict,
        prompt_hash=order.prompt_hash, model_id=order.model_id,
        state_hash=order.state_hash, human_approval_ts=order.human_approval_ts)
    return verdict


def preflight(order, adapter, cfg, db, use_llm=False, state=None, now=None):
    """Verify a plan approval, evaluate rules, then log an immutable verdict."""
    state = state if state is not None else order.state
    state_reasons: list[str] = []
    state_age = state_lock.state_age(state, now)
    if order.state_hash or order.plan_id:
        state_reasons = state_lock.verify_state(order.state_hash, state, cfg, now)
        if not state_reasons:
            state_reasons = state_lock.enforce_drift(
                state, order.symbol, adapter.snapshot(order.symbol).mid, cfg)
    snap = adapter.snapshot(order.symbol)
    if state_reasons:
        res = P.Result(decision="block", rules=["toctou:" + r for r in state_reasons])
        return _verdict(order, adapter, cfg, db, res, snap, None, state,
                        state_reasons, [], state_age, use_llm)

    res = P.evaluate(order, snap, cfg, {"daily": audit.daily_notional(db, order.agent_id),
                                       "recent": audit.recent_count(db, order.agent_id)})
    taint.assess(order, cfg, res)

    llm = None
    if use_llm and order.sources and res.decision != "block":
        try:
            llm = reasoner.review(order, snap, res)
            if P.SEV[llm["decision"]] > P.SEV[res.decision]:
                res.decision = llm["decision"]
            res.rules.append("llm_review: " + llm["reasoning"][:200])
            if float(llm["size_multiplier"]) < 1:
                res.escalate("modify", "llm_size_reduction",
                             max_notional=order.notional_usd * float(llm["size_multiplier"]))
        except Exception as exc:  # fail closed on anything the LLM touches
            res.escalate("block", f"llm_unavailable_fail_closed: {type(exc).__name__}")
    return _verdict(order, adapter, cfg, db, res, snap, llm, state,
                    [], [], state_age, use_llm)
