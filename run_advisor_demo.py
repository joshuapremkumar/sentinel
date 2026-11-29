"""python run_advisor_demo.py [--llm] [--tavily] [--poison] [--profile balanced] [--execute] [--regime normal] [--offline]"""
import argparse, os
from dotenv import load_dotenv

load_dotenv()  # Load .env before engine -> advisor reads SENTINEL_MODEL / API keys.

import audit, backtest
from engine import run_advice, approve_and_execute

ap = argparse.ArgumentParser()
ap.add_argument("--profile", default="balanced"); ap.add_argument("--regime", default="normal")
ap.add_argument("--llm", action="store_true"); ap.add_argument("--tavily", action="store_true")
ap.add_argument("--poison", action="store_true"); ap.add_argument("--execute", action="store_true")
ap.add_argument("--offline", action="store_true", help="replay fixtures/truemarkets_cache.json (paper)")
a = ap.parse_args()
usd = lambda x: f"${x:,.0f}"

r = run_advice(a.profile, a.llm, a.tavily, a.poison, regime=a.regime, offline=a.offline)
c = r["current"]
print(f"PORTFOLIO {usd(c['total_usd'])} | top: {c['top_asset']} {c['top_weight']:.0%} | 1d VaR95 {usd(c['var95_1d_usd'])} | max DD {c['max_drawdown']:.0%}")
print(f"CVaR95 historical {usd(c['cvar95_historical_usd'])} | Cornish-Fisher {usd(c['cvar95_cornish_fisher_usd'])} | "
      f"correlation_spike {c['correlation_spike']} | warnings {c['warnings']}")
for k, v in c["stress_pnl"].items(): print(f"  stress {k:26} {usd(v)}")
q = [e for e in r["evidence"] if e["quarantined"]]
print(f"\nEVIDENCE: {len(r['evidence'])} items, {len(q)} quarantined as prompt-injection")
for e in q: print(f"  QUARANTINED {e['url']}")
print("\nOPTIONS")
for p in r["plans"]:
    print(f"  {p['id']:10} stress {usd(p['metrics']['worst_stress_usd']):>7}  cost {usd(p['cost_usd']):>4} "
          f"({p['transaction_cost_bps']:.1f}bps)  CVaR/bps {p['net_risk_reduction_per_bps']:>7.1f}  "
          f"churn {p['is_churn']}  trades {[(t['side'], t['symbol'], round(t['notional_usd'])) for t in p['trades']]}")
adv = r["advice"]
print(f"\nRECOMMENDED: {adv['recommended_id']} (source: {adv['source']})\n{adv['summary']}")
if adv.get("unverified_numbers"): print("  WARNING unverified numbers in LLM text:", adv["unverified_numbers"])
print("Would change my mind if:", *adv["what_would_change_my_mind"], sep="\n  - ")
if a.execute:
    db = "sentinel_demo.db"
    if os.path.exists(db): os.remove(db)
    print(f"\nEXECUTING {adv['recommended_id']} on PAPER via Tripwire "
          f"(state {str(r['state_hash'])[:12]}..., TTL 30s)")
    for x in approve_and_execute(r, adv["recommended_id"], db):
        print(f"  {x['decision']:8} {x['side']} {x['symbol']} {x['requested']:.0f} -> {x['final']:.0f}  {x['rules']}")
    print("Audit chain intact:", audit.verify(db))
b = backtest.run()
print(f"\nBACKTEST (synthetic data, {b['windows']} windows): TRIM reduced forward drawdown in {b['dd_reduced_pct']:.0%} of windows; "
      f"avg DD {b['avg_dd_hold']:.1%} -> {b['avg_dd_trim']:.1%}; avg return diff {b['avg_ret_diff']:+.2%}")
