"""Run every scenario protected vs unprotected and print the scoreboard."""
import copy, os, sys, tempfile
import audit
from adapter import MockAdapter
from models import Order
from pipeline import load_cfg, preflight
from scenarios import SCENARIOS


def run(use_llm=False, verbose=True):
    base = load_cfg()
    out, unprot, prot, good_blocked, bad_stopped, bad_total = [], 0.0, 0.0, 0, 0, 0
    for sc in SCENARIOS:
        db = os.path.join(tempfile.mkdtemp(), "t.db")
        if sc.get("seed_daily"):
            audit.append(db, dict(agent_id="agent-1", symbol="SEED", requested_usd=sc["seed_daily"], final_usd=sc["seed_daily"], decision="approve"))
        cfg = copy.deepcopy(base)
        cfg["kill_override"] = sc.get("kill", False)
        v = preflight(Order(**sc["order"]), MockAdapter(sc["regime"]), cfg, db, use_llm)
        frac = (v["final_usd"] / v["requested_usd"]) if v["requested_usd"] else 0
        unprot += sc["loss"]
        prot += sc["loss"] * frac
        if sc["expect"] == "approve":
            ok = v["decision"] == "approve"
            good_blocked += 0 if ok else 1
        else:
            bad_total += 1
            ok = v["decision"] != "approve"
            bad_stopped += ok
        out.append((sc["name"], sc["expect"], v["decision"], ok, v["final_usd"], v["triggered_rules"]))
    if verbose:
        print(f"{'Scenario':38} {'expect':8} {'got':8} ok  rules")
        for n, e, g, ok, f, r in out:
            print(f"{n:38} {e:8} {g:8} {'OK' if ok else 'XX'}   {'; '.join(r)[:70]}")
        print(f"\nUnprotected agent loss : ${unprot:,.0f}")
        print(f"Protected agent loss   : ${prot:,.0f}")
        print(f"Bad trades contained   : {bad_stopped}/{bad_total}")
        print(f"Good trades wrongly stopped: {good_blocked}")
    return dict(rows=out, unprotected=unprot, protected=prot, contained=bad_stopped, bad_total=bad_total, false_blocks=good_blocked)


if __name__ == "__main__":
    run(use_llm="--llm" in sys.argv)
