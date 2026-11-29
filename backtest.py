"""Walk-forward check on (synthetic or real) history: does the TRIM plan reduce forward drawdown?
Swap MockData for real True Markets candles to get a meaningful track record."""
import risk, planner
from adapter import MockAdapter
from data import MockData, DEMO_USD


def run(data=None, horizon=15, step=10, start=90, profile="balanced"):
    data = data or MockData()
    hist, rows = data.history(), []
    n = len(next(iter(hist.values())))
    for t in range(start, n - horizon, step):
        h_slice = {s: v[: t + 1] for s, v in hist.items()}
        p = {s: v[-1] for s, v in h_slice.items()}
        h = {s: DEMO_USD.get(s, 0) / p[s] for s in p}
        plan = next(x for x in planner.build_plans(h, p, h_slice, profile, MockAdapter()) if x["id"] == "TRIM")
        v0 = risk.total(h, p)
        w_hold = risk.weights(h, p)
        fut = {s: v[t: t + horizon + 1] for s, v in hist.items()}
        w_trim = plan["metrics"]["weights"]

        def fwd(w):
            rets = [sum(w[s] * (fut[s][i] / fut[s][i - 1] - 1) for s in w) for i in range(1, horizon + 1)]
            tot = 1.0
            for r in rets: tot *= 1 + r
            return tot - 1, risk.max_drawdown(rets)
        rh, dh = fwd(w_hold); rt, dt = fwd(w_trim)
        rt -= plan["cost_usd"] / v0
        rows.append(dict(day=t, hold_ret=rh, trim_ret=rt, hold_dd=dh, trim_dd=dt))
    k = len(rows)
    return dict(rows=rows, windows=k,
                avg_ret_diff=sum(r["trim_ret"] - r["hold_ret"] for r in rows) / k,
                dd_reduced_pct=sum(r["trim_dd"] <= r["hold_dd"] for r in rows) / k,
                avg_dd_hold=sum(r["hold_dd"] for r in rows) / k, avg_dd_trim=sum(r["trim_dd"] for r in rows) / k)
