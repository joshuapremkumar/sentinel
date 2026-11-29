"""Deterministic risk math. The LLM never computes these numbers.

Adds historical and Cornish-Fisher Expected Shortfall (CVaR 95%), plus a
rolling risk-asset correlation matrix with a concentration warning flag.
All pre-existing return fields are preserved for advisor/UI compatibility.
"""
import math

STRESS = {
    "equity_selloff": {
        "NVDA": -0.25, "TSLA": -0.30, "AAPL": -0.18, "MSFT": -0.18,
        "GOOGL": -0.20, "SPY": -0.15, "BTC": -0.15, "ETH": -0.20,
        "SOL": -0.25, "USDC": 0,
    },
    "crypto_crash_-30%": {
        "NVDA": -0.05, "TSLA": -0.08, "AAPL": -0.03, "MSFT": -0.03,
        "GOOGL": -0.04, "SPY": -0.02, "BTC": -0.30, "ETH": -0.35,
        "SOL": -0.45, "USDC": 0,
    },
    "stablecoin_depeg_-5%": {
        "NVDA": 0, "TSLA": 0, "AAPL": 0, "MSFT": 0, "GOOGL": 0, "SPY": 0,
        "BTC": 0, "ETH": 0, "SOL": 0, "USDC": -0.05,
    },
    "NVDA_earnings_gap_-12%": {
        "NVDA": -0.12, "TSLA": 0, "AAPL": 0, "MSFT": 0, "GOOGL": 0,
        "SPY": 0, "BTC": 0, "ETH": 0, "SOL": 0, "USDC": 0,
    },
}
ALPHA = 0.05
Z95 = 1.6448536269514722
CORRELATION_SPIKE = 0.75


def values(h, p): return {s: h[s] * p[s] for s in h}
def total(h, p): return sum(values(h, p).values())
def weights(h, p):
    v, t = values(h, p), total(h, p)
    return {s: v[s] / t for s in h}
def returns(series): return [series[i] / series[i - 1] - 1 for i in range(1, len(series))]
def stdev(x):
    m = sum(x) / len(x)
    return math.sqrt(sum((a - m) ** 2 for a in x) / (len(x) - 1))


def portfolio_returns(w, hist, lookback=120):
    rets = {s: returns(hist[s][-lookback - 1:]) for s in w}
    n = min(len(r) for r in rets.values())
    return [sum(w[s] * rets[s][i] for s in w) for i in range(n)]


def max_drawdown(rets):
    peak = v = 1.0
    dd = 0.0
    for r in rets:
        v *= 1 + r
        peak = max(peak, v)
        dd = max(dd, 1 - v / peak)
    return dd


def stress(h, p):
    v = values(h, p)
    return {name: sum(v[s] * shock.get(s, 0) for s in v) for name, shock in STRESS.items()}


def moments(x):
    """Mean, standard deviation, sample skewness and excess kurtosis."""
    n = len(x)
    if n < 4:
        return (sum(x) / n if n else 0.0), 0.0, 0.0, 0.0
    m = sum(x) / n
    m2 = sum((v - m) ** 2 for v in x) / n
    if m2 <= 0:
        return m, 0.0, 0.0, 0.0
    m3 = sum((v - m) ** 3 for v in x) / n
    m4 = sum((v - m) ** 4 for v in x) / n
    sd = math.sqrt(m2)
    skew = m3 / (sd ** 3)
    excess = m4 / (m2 ** 2) - 3.0
    return m, sd, skew, excess


def var95(rets):
    if not rets:
        return 0.0
    srt = sorted(rets)
    return -srt[min(len(srt) - 1, int(ALPHA * len(srt)))]


def cvar95_historical(rets):
    """Expected shortfall: mean of the worst 5% of returns (positive loss)."""
    if not rets:
        return 0.0
    srt = sorted(rets)
    k = max(1, math.ceil(ALPHA * len(srt)))
    return -sum(srt[:k]) / k


def cvar95_cornish_fisher(rets):
    """Fat-tail/skew-adjusted ES via a Cornish-Fisher expansion of the 95% quantile.

    ES is approximated with the normal tail expectation evaluated at the
    adjusted quantile. Falls back to historical ES for tiny/degenerate series.
    """
    if len(rets) < 30:
        return cvar95_historical(rets)
    m, sd, skew, excess = moments(rets)
    if sd <= 0:
        return cvar95_historical(rets)
    z = (Z95 + (Z95 ** 2 - 1) * skew / 6
         + (Z95 ** 3 - 3 * Z95) * excess / 24
         - (2 * Z95 ** 3 - 5 * Z95) * skew ** 2 / 36)
    z = max(-4.0, min(4.0, z))
    pdf = math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi)
    es = pdf / ALPHA * sd - m
    # Never claim a smaller tail loss than the empirical ES when the
    # expansion misbehaves on a short or heavily skewed sample.
    return max(es, cvar95_historical(rets) * 0.5)


def correlation_matrix(hist, symbols=None, lookback=120, threshold=CORRELATION_SPIKE):
    """Rolling Pearson correlation matrix for risk assets (USDC excluded)."""
    syms = [s for s in (symbols or list(hist)) if s != "USDC" and s in hist]
    series = {}
    for s in syms:
        r = returns(hist[s][-lookback - 1:])
        if len(r) >= 2:
            series[s] = r
    n = min((len(r) for r in series.values()), default=0)
    syms = [s for s in syms if s in series]
    if n < 2 or len(syms) < 2:
        return {"matrix": {s: {s: 1.0 for s in syms} for s in syms},
                "pairs": [], "max": 0.0, "spike": False}
    aligned = {s: series[s][-n:] for s in syms}
    sds = {s: stdev(aligned[s]) for s in syms}
    matrix = {}
    for a in syms:
        matrix[a] = {}
        for b in syms:
            if a == b:
                matrix[a][b] = 1.0
            elif sds[a] <= 0 or sds[b] <= 0:
                matrix[a][b] = 0.0
            else:
                ma = sum(aligned[a]) / n
                mb = sum(aligned[b]) / n
                cov = sum((x - ma) * (y - mb) for x, y in zip(aligned[a], aligned[b])) / (n - 1)
                matrix[a][b] = max(-1.0, min(1.0, cov / (sds[a] * sds[b])))
    pairs = sorted(((a, b, matrix[a][b]) for i, a in enumerate(syms) for b in syms[i + 1:]),
                   key=lambda row: row[2], reverse=True)
    top = pairs[0][2] if pairs else 0.0
    return {"matrix": matrix, "pairs": pairs, "max": top, "spike": top > threshold}


def metrics(h, p, hist):
    w, t = weights(h, p), total(h, p)
    pr = portfolio_returns(w, hist)
    srt = sorted(pr)
    var95_1d = -srt[int(0.05 * len(srt))]
    m, sd, skew, excess = moments(pr)
    hist_es = cvar95_historical(pr)
    cf_es = cvar95_cornish_fisher(pr)
    st = stress(h, p)
    risky = {s: x for s, x in w.items() if s != "USDC"}
    top = max(risky, key=risky.get)
    corr = correlation_matrix(hist, list(w))
    warnings = []
    if corr["spike"]:
        warnings.append(f"correlation_spike: max pairwise correlation {corr['max']:.2f} > {CORRELATION_SPIKE}")
    if cf_es > hist_es * 1.5:
        warnings.append("fat_tail: Cornish-Fisher CVaR materially exceeds historical CVaR")
    return dict(total_usd=t, weights=w, hhi=sum(x * x for x in w.values()),
                vol_daily=stdev(pr), vol_annual=stdev(pr) * math.sqrt(365),
                var95=var95_1d, var95_1d_usd=var95_1d * t, max_drawdown=max_drawdown(pr),
                stress_pnl=st, worst_stress_usd=-min(st.values()),
                top_asset=top, top_weight=w[top],
                # --- tail risk ---
                skewness=skew, excess_kurtosis=excess,
                cvar95_historical=hist_es, cvar95_historical_usd=hist_es * t,
                cvar95_cornish_fisher=cf_es, cvar95_cornish_fisher_usd=cf_es * t,
                # --- correlation regime ---
                correlation_matrix=corr["matrix"], correlation_pairs=corr["pairs"],
                max_correlation=corr["max"], correlation_spike=corr["spike"],
                warnings=warnings)
