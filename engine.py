"""Orchestration: data -> risk -> plans -> advice -> human approval -> Tripwire."""
import os
import adapter as adapter_mod
import advisor, data as data_mod, planner, research, risk, state_lock, tm_client
from executor import execute
from pipeline import load_cfg


def _live_requested(offline: bool) -> bool:
    return offline or os.environ.get("TM_LIVE", "0") in ("1", "true", "yes", "on")


def run_advice(profile="balanced", use_llm=False, use_tavily=False, poison=False,
               data=None, regime="normal", *, offline=False, adapter=None,
               cache_file=None, now=None):
    """Produce advice plus a TOCTOU state snapshot backing a human approval."""
    live = _live_requested(offline)
    gateway = tm_client.TMGateway(cache_file=cache_file) if live else None
    if data is None:
        data = (data_mod.build_data(offline=offline, gateway=gateway, cache_file=cache_file)
                if live else data_mod.MockData())
    if adapter is None:
        adapter = (adapter_mod.build_adapter(offline=offline, gateway=gateway,
                                             cache_file=cache_file, regime=regime)
                   if live else adapter_mod.MockAdapter(regime))

    h, p, hist = data.holdings(), data.prices(), data.history()
    current = risk.metrics(h, p, hist)
    evidence = research.gather([s for s in h], use_tavily, poison)
    plans = planner.build_plans(h, p, hist, profile, adapter)
    clean = [e for e in evidence if not e["quarantined"]]
    state = state_lock.make_state(data, adapter, now=now)
    advice = advisor.advise(plans, clean, current, profile, use_llm)
    prompt_hash = state_lock.hash_prompt(
        profile, current["total_usd"],
        [(e["id"], e.get("wrapped_text", e["text"])) for e in clean],
        [(x["id"], x["trades"], x["cost_usd"]) for x in plans])
    return dict(current=current, evidence=evidence, plans=plans, advice=advice,
                data=data, adapter=adapter, profile=profile, state=state,
                state_hash=state["hash"], state_ts=state["ts"],
                prompt_hash=prompt_hash, model_id=advice.get("model_id"),
                offline=live and tm_client.offline())


def approve_and_execute(result, plan_id, db="sentinel.db", use_llm=False,
                        human_approval_ts=None):
    plan = next(p for p in result["plans"] if p["id"] == plan_id)
    cfg = load_cfg("policy_advisor.yaml")
    state = result.get("state") or state_lock.make_state(
        result.get("data") or data_mod.MockData(), result["adapter"])
    return execute(plan, result["evidence"], result["adapter"], cfg, db, use_llm,
                   state_hash=result.get("state_hash") or state["hash"],
                   state=state, state_ts=result.get("state_ts", state["ts"]),
                   prompt_hash=result.get("prompt_hash"),
                   model_id=result.get("model_id"),
                   human_approval_ts=human_approval_ts)
