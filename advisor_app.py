"""streamlit run advisor_app.py"""
import html, os, random, time
from dotenv import load_dotenv

load_dotenv()  # Load .env before anything reads OPENAI_API_KEY / TAVILY_API_KEY / TM_*.

import altair as alt
import pandas as pd, yaml, streamlit as st
import adapter as adapter_mod, audit, backtest, data as data_mod
from engine import run_advice, approve_and_execute

DB = "sentinel.db"
usd = lambda x: f"${x:,.0f}"
_TRUE = {"1", "true", "yes", "on"}
HOLDINGS_COLUMNS = ["symbol", "asset_class", "quantity", "price", "market_value", "weight"]
ASSET_CLASS = {
    "NVDA": "Equity", "TSLA": "Equity", "AAPL": "Equity", "MSFT": "Equity",
    "GOOGL": "Equity", "SPY": "ETF", "BTC": "Crypto", "ETH": "Crypto",
    "SOL": "Crypto", "USDC": "Stablecoin",
}
CLASS_COLORS = {
    "Equity": "#38BDF8", "ETF": "#60A5FA",
    "Crypto": "#A855F7", "Stablecoin": "#10B981",
}
PLAN_COLORS = {
    "HOLD": "#64748B", "TRIM": "#38BDF8",
    "DERISK": "#F59E0B", "REBALANCE": "#10B981",
}
STRESS_LABELS = {
    "equity_selloff": "Equity selloff",
    "crypto_crash_-30%": "Crypto crash",
    "stablecoin_depeg_-5%": "Stablecoin depeg",
    "NVDA_earnings_gap_-12%": "NVDA earnings gap",
}
_CHART_TEXT = "#F1F5F9"
_CHART_MUTED = "#94A3B8"
_CHART_GRID = "#1E293B"

_APP_CSS = """
<style>
:root {
  --sentinel-bg: #0B1120;
  --sentinel-panel: #111827;
  --sentinel-panel-2: #0F172A;
  --sentinel-line: #1E293B;
  --sentinel-text: #F1F5F9;
  --sentinel-muted: #94A3B8;
  --sentinel-cyan: #38BDF8;
  --sentinel-amber: #F59E0B;
  --sentinel-crimson: #EF4444;
  --sentinel-emerald: #10B981;
}
[data-testid="stAppViewContainer"] {
  background:
    radial-gradient(1100px 520px at 8% -12%, rgba(56, 189, 248, 0.11), transparent 62%),
    radial-gradient(900px 480px at 100% 0%, rgba(16, 185, 129, 0.06), transparent 58%),
    var(--sentinel-bg);
}
[data-testid="stSidebar"] {
  background: linear-gradient(180deg, #111827 0%, #0B1120 100%);
  border-right: 1px solid var(--sentinel-line);
}

/* Gradient command banner with a glowing shield/radar badge. */
.sentinel-hero {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 1.25rem;
  padding: 1.35rem 1.6rem;
  margin: 0.25rem 0 0.9rem;
  border-radius: 16px;
  border: 1px solid rgba(56, 189, 248, 0.28);
  background:
    radial-gradient(680px 220px at 6% 10%, rgba(56, 189, 248, 0.20), transparent 62%),
    linear-gradient(120deg, #111827 0%, #0B1120 58%, #0F2A3D 100%);
  box-shadow: 0 18px 42px rgba(0, 0, 0, 0.36), inset 0 1px 0 rgba(56, 189, 248, 0.12);
}
.sentinel-hero__brand { display: flex; align-items: center; gap: 1rem; }
.sentinel-shield {
  position: relative;
  width: 58px;
  height: 58px;
  flex: 0 0 58px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 1.7rem;
  color: #E0F2FE;
  background: radial-gradient(circle at 32% 28%, rgba(56, 189, 248, 0.48), rgba(15, 23, 42, 0.96) 72%);
  border: 1px solid rgba(56, 189, 248, 0.78);
  box-shadow: 0 0 0 6px rgba(56, 189, 248, 0.08), 0 0 30px rgba(56, 189, 248, 0.42);
}
.sentinel-shield::after {
  content: "";
  position: absolute;
  inset: -9px;
  border-radius: 50%;
  border: 1px solid rgba(56, 189, 248, 0.26);
  animation: sentinel-pulse 2.8s ease-in-out infinite;
}
@keyframes sentinel-pulse {
  0%, 100% { transform: scale(0.96); opacity: 0.45; }
  50% { transform: scale(1.06); opacity: 0.95; }
}
.sentinel-hero__eyebrow {
  font-size: 0.7rem;
  font-weight: 700;
  letter-spacing: 0.2em;
  text-transform: uppercase;
  color: var(--sentinel-cyan);
}
.sentinel-hero__title {
  font-size: 2.1rem;
  line-height: 1.05;
  font-weight: 700;
  letter-spacing: -0.03em;
  color: var(--sentinel-text);
}
.sentinel-hero__subtitle { margin-top: 0.2rem; font-size: 0.92rem; color: var(--sentinel-muted); }
.sentinel-flow { display: flex; align-items: center; flex-wrap: wrap; gap: 0.5rem; }
.sentinel-flow__pill {
  padding: 0.38rem 0.78rem;
  border-radius: 999px;
  border: 1px solid rgba(56, 189, 248, 0.38);
  background: rgba(56, 189, 248, 0.10);
  color: #E0F2FE;
  font-size: 0.76rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06);
}
.sentinel-flow__arrow { color: var(--sentinel-cyan); font-weight: 700; }

/* KPI cards: the keyed container scopes each accent to its metric. */
[data-testid="stMetric"] {
  position: relative;
  background: linear-gradient(135deg, rgba(17, 24, 39, 0.98) 0%, rgba(11, 17, 32, 0.94) 100%);
  border: 1px solid var(--sentinel-line);
  border-left: 4px solid var(--sentinel-cyan);
  border-radius: 12px;
  padding: 0.85rem 1rem;
  box-shadow: 0 12px 26px rgba(0, 0, 0, 0.28);
  transition: transform 160ms ease, box-shadow 160ms ease;
}
[data-testid="stMetric"]:hover {
  transform: translateY(-2px);
  box-shadow: 0 16px 34px rgba(0, 0, 0, 0.36);
}
[data-testid="stMetric"] label {
  color: var(--sentinel-muted) !important;
  font-weight: 600 !important;
  font-size: 0.74rem !important;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
[data-testid="stMetric"] [data-testid="stMetricValue"] {
  color: var(--sentinel-text) !important;
  font-weight: 700 !important;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}
.st-key-kpi-var [data-testid="stMetric"],
.st-key-kpi-cvar-historical [data-testid="stMetric"],
.st-key-kpi-cvar-cf [data-testid="stMetric"] {
  border-left-color: var(--sentinel-amber);
  background: linear-gradient(135deg, rgba(120, 53, 15, 0.22) 0%, rgba(17, 24, 39, 0.96) 68%);
}
.st-key-kpi-stress [data-testid="stMetric"] {
  border-left-color: var(--sentinel-crimson);
  background: linear-gradient(135deg, rgba(127, 29, 29, 0.24) 0%, rgba(17, 24, 39, 0.96) 68%);
}

/* Tripwire verdict pills and legend. */
.sentinel-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.22rem 0.62rem;
  border-radius: 999px;
  font-size: 0.7rem;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  white-space: nowrap;
}
.sentinel-pill--allow {
  color: #D1FAE5;
  background: rgba(16, 185, 129, 0.16);
  border: 1px solid rgba(16, 185, 129, 0.55);
  box-shadow: 0 0 18px rgba(16, 185, 129, 0.16);
}
.sentinel-pill--warn {
  color: #FEF3C7;
  background: rgba(245, 158, 11, 0.16);
  border: 1px solid rgba(245, 158, 11, 0.55);
  box-shadow: 0 0 18px rgba(245, 158, 11, 0.16);
}
.sentinel-pill--block {
  color: #FEE2E2;
  background: rgba(239, 68, 68, 0.16);
  border: 1px solid rgba(239, 68, 68, 0.58);
  box-shadow: 0 0 18px rgba(239, 68, 68, 0.18);
}
.sentinel-pill--neutral {
  color: var(--sentinel-muted);
  background: rgba(148, 163, 184, 0.12);
  border: 1px solid rgba(148, 163, 184, 0.35);
}
.sentinel-legend { display: flex; flex-wrap: wrap; gap: 0.45rem; margin: 0.3rem 0 0.6rem; }
.sentinel-verdicts {
  display: grid;
  gap: 0.45rem;
  margin: 0.6rem 0;
}
.sentinel-verdict {
  display: flex;
  align-items: baseline;
  gap: 0.65rem;
  padding: 0.55rem 0.7rem;
  border-radius: 10px;
  border: 1px solid var(--sentinel-line);
  background: rgba(17, 24, 39, 0.82);
  color: var(--sentinel-text);
  font-size: 0.87rem;
}
.sentinel-evidence {
  padding: 0.65rem 0.8rem;
  margin: 0.45rem 0;
  border-radius: 10px;
  border: 1px solid var(--sentinel-line);
  background: rgba(17, 24, 39, 0.74);
  color: var(--sentinel-text);
  font-size: 0.87rem;
}
.sentinel-evidence--clean {
  border-color: rgba(16, 185, 129, 0.42);
  border-left: 4px solid var(--sentinel-emerald);
  background: linear-gradient(120deg, rgba(16, 185, 129, 0.12), rgba(17, 24, 39, 0.78) 62%);
}
.sentinel-evidence--block {
  border-color: rgba(239, 68, 68, 0.78);
  border-left: 4px solid var(--sentinel-crimson);
  background: linear-gradient(120deg, rgba(127, 29, 29, 0.32), rgba(17, 24, 39, 0.86) 68%);
  box-shadow: 0 0 22px rgba(239, 68, 68, 0.18);
}
.sentinel-evidence__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
  flex-wrap: wrap;
}
.sentinel-evidence__meta { margin-top: 0.2rem; color: var(--sentinel-muted); font-size: 0.75rem; }
.sentinel-evidence a { color: var(--sentinel-cyan); text-decoration: none; }
.sentinel-evidence__text { margin-top: 0.35rem; color: var(--sentinel-muted); }

/* Candidate plan cards with semantic accents and a glowing LLM selection badge. */
.st-key-plan-hold,
.st-key-plan-trim,
.st-key-plan-derisk,
.st-key-plan-rebalance {
  border-top: 4px solid var(--plan-accent) !important;
  box-shadow: 0 12px 30px rgba(0, 0, 0, 0.28), inset 0 1px 0 rgba(255, 255, 255, 0.04);
  overflow: hidden;
}
.st-key-plan-hold { --plan-accent: #64748B; }
.st-key-plan-trim { --plan-accent: #38BDF8; }
.st-key-plan-derisk { --plan-accent: #F59E0B; }
.st-key-plan-rebalance { --plan-accent: #10B981; }
.sentinel-plan__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  flex-wrap: wrap;
  margin-bottom: 0.35rem;
}
.sentinel-plan__id {
  color: var(--plan-accent);
  font-size: 1rem;
  font-weight: 800;
  letter-spacing: 0.08em;
}
.sentinel-plan__badge {
  padding: 0.2rem 0.55rem;
  border-radius: 999px;
  font-size: 0.65rem;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: #D1FAE5;
  background: rgba(16, 185, 129, 0.18);
  border: 1px solid rgba(16, 185, 129, 0.62);
  box-shadow: 0 0 18px rgba(16, 185, 129, 0.42);
}
.sentinel-plan__rule { width: 100%; height: 2px; border-radius: 2px; background: var(--plan-accent); }
.sentinel-plan__trades { color: var(--sentinel-muted); font-size: 0.76rem; line-height: 1.35; }

/* Sidebar surfaces lift key badges and regime controls off #111827. */
.st-key-sb-credentials,
.st-key-sb-status,
.st-key-sb-controls {
  padding: 0.65rem 0.75rem;
  margin-bottom: 0.7rem;
  border-radius: 12px;
  border: 1px solid #334155;
  background: linear-gradient(145deg, #111827 0%, #0F172A 100%);
  box-shadow: 0 8px 20px rgba(0, 0, 0, 0.24), inset 0 1px 0 rgba(56, 189, 248, 0.08);
}
.st-key-sb-status { border-color: rgba(56, 189, 248, 0.34); }
.st-key-sb-controls { border-color: rgba(56, 189, 248, 0.22); }
[data-testid="stSidebar"] [data-testid="stToggle"] label { font-weight: 600; }
button[kind="primary"] {
  background: linear-gradient(135deg, #38BDF8 0%, #0EA5E9 100%) !important;
  color: #06111F !important;
  border: 1px solid #7DD3FC !important;
  font-weight: 700 !important;
}
@media (prefers-reduced-motion: reduce) {
  .sentinel-shield::after { animation: none; }
  [data-testid="stMetric"] { transition: none; }
}
</style>
"""

_HEADER_HTML = """
<div class="sentinel-hero" role="banner">
  <div class="sentinel-hero__brand">
    <span class="sentinel-shield" aria-hidden="true">🛡</span>
    <div>
      <div class="sentinel-hero__eyebrow">Sentinel · True Markets paper</div>
      <div class="sentinel-hero__title">Sentinel</div>
      <div class="sentinel-hero__subtitle">AI portfolio advisor with a pre-trade firewall</div>
    </div>
  </div>
  <div class="sentinel-flow" aria-label="Decision pipeline">
    <span class="sentinel-flow__pill">Advise</span>
    <span class="sentinel-flow__arrow">→</span>
    <span class="sentinel-flow__pill">Verify</span>
    <span class="sentinel-flow__arrow">→</span>
    <span class="sentinel-flow__pill">Execute</span>
    <span class="sentinel-flow__arrow">→</span>
    <span class="sentinel-flow__pill">Explain</span>
  </div>
</div>
"""


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    return default if raw is None else raw.strip().lower() in _TRUE


def _cfg() -> dict:
    with open("policy_advisor.yaml") as f:
        return yaml.safe_load(f)


def _badge(name: str, ready: bool, *, ready_label: str | None = None,
           missing_label: str | None = None) -> str:
    label = (ready_label or f"{name} ready") if ready else (missing_label or f"{name} missing")
    return f":green-badge[{label}]" if ready else f":orange-badge[{label}]"


def _status_pill(label: str, tone: str) -> str:
    tone = tone if tone in {"allow", "warn", "block", "neutral"} else "neutral"
    return f'<span class="sentinel-pill sentinel-pill--{tone}">{html.escape(str(label))}</span>'


def _verdict_pill(decision: str) -> str:
    if decision == "approve":
        return _status_pill("ALLOW", "allow")
    if decision == "modify":
        return _status_pill("REDUCE / STAGED", "warn")
    return _status_pill("BLOCK", "block")


def _verdict_row(x: dict) -> str:
    detail = (f"{x.get('side', '')} {x.get('symbol', '')} "
              f"${float(x.get('requested', 0.0)):,.0f} → ${float(x.get('final', 0.0)):,.0f} · "
              f"{x.get('slice', '')} · {x.get('rules') or 'passed all rules'}")
    return f'<div class="sentinel-verdict">{_verdict_pill(str(x.get("decision", "block")))}' \
           f'<span>{html.escape(detail)}</span></div>'


def _secret_input(env_name: str, state_key: str, label: str, help_text: str) -> str:
    """Masked input seeded from env/.env and mirrored into env + session state."""
    if state_key not in st.session_state:
        st.session_state[state_key] = os.getenv(env_name, "")
    value = (st.text_input(label, type="password", key=state_key, help=help_text) or "").strip()
    if value:
        os.environ[env_name] = value
    else:
        os.environ.pop(env_name, None)
    return value


def _env_toggle(env_name: str, state_key: str, label: str, *, default: bool = False,
                help_text: str | None = None) -> bool:
    if state_key not in st.session_state:
        st.session_state[state_key] = _env_flag(env_name, default)
    value = bool(st.toggle(label, key=state_key, help=help_text))
    os.environ[env_name] = "1" if value else "0"
    return value


def _asset_class(symbol: str) -> str:
    return ASSET_CLASS.get(symbol, "Equity")


def _altair_theme(chart: alt.Chart) -> alt.Chart:
    """Keep every chart transparent and legible on the dark fintech theme."""
    return (
        chart.properties(background="transparent")
        .configure_view(strokeOpacity=0)
        .configure_axis(
            labelColor=_CHART_MUTED, titleColor=_CHART_TEXT,
            gridColor=_CHART_GRID, domainColor="#334155",
        )
        .configure_legend(labelColor=_CHART_TEXT, titleColor=_CHART_TEXT)
    )


def _allocation_charts(weights: dict[str, float]) -> tuple[alt.Chart, alt.Chart]:
    """Asset-class-coloured allocation bars plus an asset-class donut."""
    df = pd.DataFrame({
        "symbol": list(weights),
        "weight": [float(v) for v in weights.values()],
    })
    df["asset_class"] = df["symbol"].map(_asset_class)
    order = df.sort_values("weight", ascending=False)["symbol"].tolist()
    classes = [name for name in CLASS_COLORS if name in set(df["asset_class"])]
    color_scale = alt.Scale(domain=classes, range=[CLASS_COLORS[name] for name in classes])
    x_max = min(1.0, max(float(df["weight"].max()) * 1.18, 0.05))

    bars = alt.Chart(df).mark_bar(cornerRadiusEnd=5).encode(
        x=alt.X("weight:Q", title="Portfolio weight",
                scale=alt.Scale(domain=[0, x_max]),
                axis=alt.Axis(format="%", grid=True)),
        y=alt.Y("symbol:N", sort=order, title=None,
                axis=alt.Axis(labelAngle=0, labelPadding=8, labelColor=_CHART_TEXT)),
        color=alt.Color("asset_class:N", scale=color_scale, legend=None),
        tooltip=[
            alt.Tooltip("symbol:N", title="Symbol"),
            alt.Tooltip("asset_class:N", title="Asset class"),
            alt.Tooltip("weight:Q", format=".1%", title="Weight"),
        ],
    )
    labels = alt.Chart(df).mark_text(
        align="left", baseline="middle", dx=6, fontSize=11,
        fontWeight=600, color=_CHART_TEXT,
    ).encode(
        x=alt.X("weight:Q", scale=alt.Scale(domain=[0, x_max]), axis=None),
        y=alt.Y("symbol:N", sort=order, axis=None),
        text=alt.Text("weight:Q", format=".1%"),
    )
    bar_chart = _altair_theme(
        (bars + labels).properties(
            width="container", height=max(320, 34 * len(df)),
            title="Allocation by holding",
        )
    )

    by_class = df.groupby("asset_class", as_index=False, sort=False)["weight"].sum()
    donut = alt.Chart(by_class).mark_arc(
        innerRadius=55, outerRadius=98, stroke="#0B1120", strokeWidth=2,
    ).encode(
        theta=alt.Theta("weight:Q", stack=True),
        color=alt.Color(
            "asset_class:N", scale=color_scale,
            legend=alt.Legend(title="Asset class", orient="bottom"),
        ),
        tooltip=[
            alt.Tooltip("asset_class:N", title="Asset class"),
            alt.Tooltip("weight:Q", format=".1%", title="Weight"),
        ],
    )
    center = alt.Chart(pd.DataFrame({"label": ["100%"]})).mark_text(
        fontSize=16, fontWeight=700, color=_CHART_TEXT,
    ).encode(text="label:N")
    donut_chart = _altair_theme(
        (donut + center).properties(width=250, height=270, title="Breakdown by asset class")
    )
    return bar_chart, donut_chart


def _stress_chart(stress_pnl: dict[str, float]) -> alt.Chart | None:
    """Amber-to-crimson loss bars, darkening with drawdown severity."""
    rows = [
        {"scenario": STRESS_LABELS.get(key, key.replace("_", " ").title()),
         "loss": max(0.0, -float(value))}
        for key, value in (stress_pnl or {}).items()
    ]
    if not rows:
        return None
    df = pd.DataFrame(rows)
    order = df.sort_values("loss", ascending=False)["scenario"].tolist()
    max_loss = max(float(df["loss"].max()), 0.01)
    bars = alt.Chart(df).mark_bar(cornerRadiusEnd=5).encode(
        x=alt.X("loss:Q", title="Simulated loss (USD)",
                scale=alt.Scale(domain=[0, max_loss * 1.18]),
                axis=alt.Axis(format="$,.0f", grid=True)),
        y=alt.Y("scenario:N", sort=order, title=None,
                axis=alt.Axis(labelAngle=0, labelPadding=8, labelColor=_CHART_TEXT)),
        color=alt.Color(
            "loss:Q",
            scale=alt.Scale(domain=[0, max_loss], range=["#F59E0B", "#EF4444"]),
            legend=None,
        ),
        tooltip=[
            alt.Tooltip("scenario:N", title="Scenario"),
            alt.Tooltip("loss:Q", format="$,.0f", title="Loss"),
        ],
    )
    labels = alt.Chart(df).mark_text(
        align="left", baseline="middle", dx=6, fontSize=11,
        fontWeight=600, color=_CHART_TEXT,
    ).encode(
        x=alt.X("loss:Q", scale=alt.Scale(domain=[0, max_loss * 1.18]), axis=None),
        y=alt.Y("scenario:N", sort=order, axis=None),
        text=alt.Text("loss:Q", format="$,.0f"),
    )
    return _altair_theme(
        (bars + labels).properties(
            width="container", height=max(230, 42 * len(df)),
            title="Stress scenario losses",
        )
    )


def _correlation_chart(matrix: dict[str, dict[str, float]] | None) -> alt.Chart | None:
    """Magma heatmap so high-correlation clusters jump out."""
    symbols = [s for s in (matrix or {}) if s != "USDC"]
    if len(symbols) < 2:
        return None
    rows = []
    for first in symbols:
        for second in symbols:
            try:
                value = float(matrix[first][second])
            except (KeyError, TypeError, ValueError):
                continue
            rows.append({"asset_a": first, "asset_b": second, "correlation": value})
    if not rows:
        return None
    df = pd.DataFrame(rows)
    cells = alt.Chart(df).mark_rect(stroke="#0B1120", strokeWidth=1).encode(
        x=alt.X("asset_b:N", sort=symbols, title=None,
                axis=alt.Axis(labelAngle=0, labelPadding=6, labelColor=_CHART_TEXT)),
        y=alt.Y("asset_a:N", sort=symbols, title=None,
                axis=alt.Axis(labelAngle=0, labelPadding=6, labelColor=_CHART_TEXT)),
        color=alt.Color(
            "correlation:Q", scale=alt.Scale(scheme="magma", domain=[-1, 1]),
            legend=alt.Legend(title="Correlation", orient="bottom"),
        ),
        tooltip=[
            alt.Tooltip("asset_a:N", title="Asset"),
            alt.Tooltip("asset_b:N", title="Versus"),
            alt.Tooltip("correlation:Q", format=".2f", title="Correlation"),
        ],
    )
    labels = alt.Chart(df).mark_text(fontSize=10).encode(
        x=alt.X("asset_b:N", sort=symbols, axis=None),
        y=alt.Y("asset_a:N", sort=symbols, axis=None),
        text=alt.Text("correlation:Q", format=".2f"),
        color=alt.condition(
            alt.datum.correlation > 0.55, alt.value("#0B1120"), alt.value("#F8FAFC"),
        ),
    )
    return _altair_theme(
        (cells + labels).properties(width=330, height=330, title="Risk-asset correlation")
    )


def _plan_card(plan: dict, selected: bool) -> None:
    """Render one bordered candidate-plan card in the current column."""
    badge = '<span class="sentinel-plan__badge">LLM pick</span>' if selected else ""
    st.markdown(
        '<div class="sentinel-plan__head">'
        f'<span class="sentinel-plan__id">{html.escape(str(plan["id"]))}</span>'
        f'{badge}<span class="sentinel-plan__rule"></span></div>',
        unsafe_allow_html=True,
    )
    st.caption(plan["description"])
    metrics = plan["metrics"]
    st.metric("Worst stress", usd(metrics["worst_stress_usd"]))
    st.metric("CVaR95 (CF)", usd(metrics["cvar95_cornish_fisher_usd"]))
    st.metric("Trading cost", usd(plan["cost_usd"]))
    st.caption(
        f"1-day VaR {usd(metrics['var95_1d_usd'])} · top holding {metrics['top_weight']:.0%} · "
        f"{'churn flagged' if plan['is_churn'] else 'cost-efficient'}"
    )
    trades = ", ".join(
        f"{t['side']} {t['symbol']} ${float(t['notional_usd']):,.0f}"
        for t in plan["trades"]
    ) or "No trades"
    st.markdown(f'<div class="sentinel-plan__trades">{html.escape(trades)}</div>',
                unsafe_allow_html=True)


def _evidence_card(ev: dict) -> None:
    """Render a quarantined alert or a clean, emerald-accented evidence card."""
    quarantined = bool(ev["quarantined"])
    tone = "block" if quarantined else "allow"
    pill = _status_pill("QUARANTINED" if quarantined else "VERIFIED CLEAN", tone)
    css_class = "sentinel-evidence--block" if quarantined else "sentinel-evidence--clean"
    head = html.escape(f"{ev['id']} · {ev['symbol']}")
    title = html.escape(str(ev.get("title") or "")[:120])
    url = html.escape(str(ev["url"]), quote=True)
    source = "mock sample" if ev["mock"] else "live result"
    published = str(ev.get("published") or "").strip()
    meta = html.escape(f"{source}" + (f" · {published}" if published else ""))
    text = html.escape(str(ev["text"][:300]))
    st.markdown(
        f'<div class="sentinel-evidence {css_class}">'
        f'<div class="sentinel-evidence__head"><strong>{head}</strong>{pill}</div>'
        f'<div class="sentinel-evidence__meta">{title} · '
        f'<a href="{url}" target="_blank" rel="noopener noreferrer">{url}</a> · {meta}</div>'
        f'<div class="sentinel-evidence__text">{text}</div></div>',
        unsafe_allow_html=True,
    )


def _decorate_holdings(rows: pd.DataFrame, price_map: dict[str, float]) -> pd.DataFrame:
    out = rows[["symbol", "quantity"]].copy()
    out["asset_class"] = out["symbol"].map(_asset_class)
    out["price"] = out["symbol"].map(price_map).astype(float).fillna(0.0)
    out["market_value"] = out["quantity"] * out["price"]
    total = float(out["market_value"].sum())
    out["weight"] = out["market_value"] / total if total > 0 else 0.0
    return out[HOLDINGS_COLUMNS]


def _normalise_holdings(raw, price_map: dict[str, float], allowed: list[str]) -> pd.DataFrame:
    """Validate editor output client-side input is not a security boundary."""
    df = pd.DataFrame(raw)
    if df.empty:
        return pd.DataFrame(columns=HOLDINGS_COLUMNS)
    df = df.copy()
    df["symbol"] = df["symbol"].astype(str).str.strip().str.upper()
    df["symbol"] = df["symbol"].where(df["symbol"].isin(allowed), allowed[0])
    df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce").fillna(0.0).clip(lower=0.0)
    grouped = df.groupby("symbol", as_index=False)["quantity"].sum()
    rank = {s: i for i, s in enumerate(allowed)}
    grouped = grouped.sort_values("symbol", key=lambda s: s.map(rank)).reset_index(drop=True)
    return _decorate_holdings(grouped, price_map)


def _seed_holdings(source, price_map: dict[str, float], allowed: list[str]) -> pd.DataFrame:
    try:
        positions = source.holdings()
    except Exception as exc:
        raise RuntimeError(f"data source failed closed: {exc}") from exc
    rows = pd.DataFrame([{"symbol": s, "quantity": float(positions.get(s, 0.0))} for s in allowed])
    return _decorate_holdings(rows, price_map)


def _holdings_from_rows(rows: pd.DataFrame) -> dict[str, float]:
    return {str(s): float(q) for s, q in zip(rows["symbol"], rows["quantity"]) if float(q) > 0}


def _source_for(offline: bool, regime: str):
    """One data source per session/config combination; a toggle change reseeds the editor."""
    key = (offline, _env_flag("TM_LIVE", False), regime)
    if st.session_state.get("_source_key") != key:
        try:
            source = (data_mod.build_data(offline=offline)
                      if (offline or _env_flag("TM_LIVE", False)) else data_mod.MockData())
            source.holdings(), source.prices()  # fail closed before showing any holdings
            price_adapter = adapter_mod.build_adapter(offline=offline, regime=regime)
        except Exception as exc:
            raise RuntimeError(f"data source failed closed: {exc}") from exc
        st.session_state["_source_key"] = key
        st.session_state["_source_data"] = source
        st.session_state["_price_adapter"] = price_adapter
        st.session_state.pop("holdings_rows", None)
    return st.session_state["_source_data"], st.session_state["_price_adapter"]


def _price_map(source, price_adapter, allowed: list[str]) -> dict[str, float]:
    try:
        prices = {str(s): float(v) for s, v in source.prices().items()}
    except Exception as exc:
        raise RuntimeError(f"data source failed closed: {exc}") from exc
    for sym in allowed:
        px = prices.get(sym, 0.0)
        if px <= 0:
            try:
                px = float(price_adapter.snapshot(sym).mid)
            except Exception:
                px = float(data_mod.START.get(sym, 1.0))
            prices[sym] = px
    return prices


def _synthetic_history(symbol: str, price: float, days: int = data_mod.MIN_CANDLES) -> list[float]:
    """Deterministic what-if history for a newly added allowed position."""
    vol, beta = data_mod.PARAMS.get(symbol, (0.02, 1.0))
    seed = sum((i + 1) * ord(ch) for i, ch in enumerate(symbol))
    rng = random.Random(seed)
    path = [1.0]
    for _ in range(days - 1):
        path.append(path[-1] * (1 + rng.gauss(0.0004, vol * 0.6)))
    scale = price / path[-1]
    return [x * scale for x in path]


class EditedPortfolioData:
    """Data facade that swaps user-edited holdings into the active data source."""

    def __init__(self, base, holdings: dict[str, float], price_map: dict[str, float]):
        self._base = base
        self._holdings = {s: float(q) for s, q in holdings.items() if float(q) > 0}
        missing = [s for s in self._holdings if float(price_map.get(s, 0.0)) <= 0]
        if missing:
            raise ValueError(f"no trustworthy price for edited holdings: {', '.join(missing)}")
        self._prices = {s: float(price_map[s]) for s in self._holdings}

    def holdings(self) -> dict[str, float]:
        return dict(self._holdings)

    def prices(self) -> dict[str, float]:
        out = dict(self._base.prices())
        out.update(self._prices)
        return out

    def history(self) -> dict[str, list[float]]:
        hist = {s: list(v) for s, v in self._base.history().items()}
        for sym in self._holdings:
            if sym not in hist or len(hist[sym]) < data_mod.MIN_CANDLES:
                hist[sym] = _synthetic_history(sym, self._prices[sym])
        length = min(len(v) for v in hist.values())
        return {s: v[-length:] for s, v in hist.items()}


st.set_page_config(page_title="Sentinel Advisor", page_icon=":material/shield:", layout="wide")
st.markdown(_APP_CSS, unsafe_allow_html=True)
st.markdown(_HEADER_HTML, unsafe_allow_html=True)
st.caption("Decision support only, not personalised investment advice. Paper trading. Human approval required.")

with st.sidebar:
    with st.container(key="sb-credentials"):
        with st.expander("API keys & credentials", expanded=False):
            openai_key = _secret_input(
                "OPENAI_API_KEY", "cfg_openai_key", "OPENAI_API_KEY",
                "Enables structured OpenAI explanations. Blank uses the deterministic fallback.")
            tavily_key = _secret_input(
                "TAVILY_API_KEY", "cfg_tavily_key", "TAVILY_API_KEY",
                "Enables live news. Blank uses clearly labelled mock evidence.")
            tm_key_file = _secret_input(
                "TM_KEY_FILE", "cfg_tm_key_file", "TM_KEY_FILE",
                "Path to the True Markets paper key JSON read by the SDK.")
            tm_live = _env_toggle(
                "TM_LIVE", "cfg_tm_live", "Use True Markets paper API (TM_LIVE)",
                default=False,
                help_text="Off uses mock adapter data; on uses the paper SDK (still gated by TM_PAPER=1).")
            st.caption("Sentinel/SDK read `TM_KEY_FILE`; `TM_API_KEY` / `TM_PRIVATE_KEY` are not used.")

    openai_ready = bool(openai_key)
    tavily_ready = bool(tavily_key)
    tm_ready = bool(tm_key_file)
    paper_ok = _env_flag("TM_PAPER", True)
    with st.container(key="sb-status"):
        st.caption("Integration status")
        st.markdown(
            f"{_badge('OpenAI', openai_ready)} {_badge('Tavily', tavily_ready)} "
            f"{_badge('True Markets', tm_ready, ready_label='TM key ready', missing_label='TM key missing')} "
            f"{':green-badge[TM paper]' if paper_ok else ':orange-badge[TM paper off]'}"
        )

    with st.container(key="sb-controls"):
        st.caption("Analysis controls")
        profile = st.selectbox("Risk profile", ["conservative", "balanced", "aggressive"], index=1)
        regime = st.selectbox("Market regime (mock)", ["normal", "after_hours", "thin", "stressed"])
        use_llm = st.toggle("OpenAI explanations", value=openai_ready)
        use_tavily = st.toggle("Live Tavily news", value=tavily_ready)
        poison = st.toggle("Inject poisoned article (attack demo)")
        offline = st.toggle("Offline cached replay (True Markets fixtures)")
        go = st.button("Analyze portfolio", type="primary")

    if use_llm and not openai_ready:
        st.warning("Enter `OPENAI_API_KEY` under **API keys & credentials**, or turn off OpenAI explanations. "
                   "Continuing with deterministic explanations.", title="OpenAI key missing")
    if use_tavily and not tavily_ready:
        st.warning("Enter `TAVILY_API_KEY` under **API keys & credentials**, or turn off Live Tavily news. "
                   "Continuing with labelled mock evidence.", title="Tavily key missing")
    if tm_live and not tm_ready and not offline:
        st.warning("Enter `TM_KEY_FILE` under **API keys & credentials** or enable offline replay before "
                   "using the True Markets paper API.", title="True Markets key missing")

use_llm = use_llm and openai_ready
use_tavily = use_tavily and tavily_ready

cfg = _cfg()
allowed = [str(s).upper() for s in cfg["allowed_symbols"]]
source_label = "offline replay" if offline else ("True Markets paper" if tm_live else "mock")
try:
    source, price_adapter = _source_for(offline, regime)
    price_map = _price_map(source, price_adapter, allowed)
    if "holdings_rows" not in st.session_state:
        st.session_state.holdings_rows = _seed_holdings(source, price_map, allowed)
    else:
        # Refresh derived columns against the current source prices without touching edits.
        committed = st.session_state.holdings_rows[["symbol", "quantity"]]
        st.session_state.holdings_rows = _decorate_holdings(committed, price_map)
except Exception as exc:
    st.error(f"Data source failed closed: {exc}")
    st.stop()

with st.expander("Portfolio Holdings", expanded=True):
    st.caption(f"Source: {source_label}. Only **Symbol** and **Quantity** are editable; "
               "price, market value and weight refresh after **Analyze portfolio**.")
    edited = st.data_editor(
        st.session_state.holdings_rows,
        key="holdings_editor",
        num_rows="dynamic",
        on_change="ignore",  # commit on Analyze instead of rerunning on every cell edit
        hide_index=True,
        height=380,
        alt="Editable portfolio holdings with symbol, asset class, quantity, price, market value and weight",
        column_config={
            "symbol": st.column_config.SelectboxColumn(
                "Symbol", options=allowed, default=allowed[0], required=True, pinned=True),
            "asset_class": st.column_config.TextColumn("Asset class", disabled=True),
            "quantity": st.column_config.NumberColumn(
                "Quantity", min_value=0.0, step=0.01, default=0.0, format="%,.4f"),
            "price": st.column_config.NumberColumn("Price", disabled=True, format="$%,.2f"),
            "market_value": st.column_config.NumberColumn("Market value", disabled=True, format="$%,.2f"),
            "weight": st.column_config.NumberColumn("Weight %", disabled=True, format="percent"),
        },
    )
    rows = _normalise_holdings(edited, price_map, allowed)
    st.session_state.holdings_rows = rows
    holdings = _holdings_from_rows(rows)
    st.session_state.active_symbols = [s for s in allowed if holdings.get(s, 0.0) > 0]
    st.caption(f"Active symbols (synced to the session allowlist): "
               f"{', '.join(st.session_state.active_symbols) or 'none'}")

if not holdings:
    st.error("Add at least one holding with a positive quantity before analysing.")
    st.stop()

try:
    edited_data = EditedPortfolioData(source, holdings, price_map)
except Exception as exc:
    st.error(f"Portfolio edit rejected: {exc}")
    st.stop()

if go or "res" not in st.session_state:
    try:
        st.session_state.res = run_advice(profile, use_llm, use_tavily, poison,
                                          data=edited_data, regime=regime, offline=offline)
    except Exception as exc:
        st.error(f"Data source failed closed: {exc}")
        st.stop()
r = st.session_state.res
c, adv = r["current"], r["advice"]

a, b, d, e, f, g = st.columns(6)
with a.container(key="kpi-portfolio"):
    st.metric("Portfolio", usd(c["total_usd"]))
with b.container(key="kpi-top"):
    st.metric("Top holding", f"{c['top_asset']} {c['top_weight']:.0%}")
with d.container(key="kpi-var"):
    st.metric("1-day VaR (95%)", usd(c["var95_1d_usd"]))
with e.container(key="kpi-cvar-historical"):
    st.metric("CVaR95 (historical)", usd(c["cvar95_historical_usd"]))
with f.container(key="kpi-cvar-cf"):
    st.metric("CVaR95 (Cornish-Fisher)", usd(c["cvar95_cornish_fisher_usd"]))
with g.container(key="kpi-stress"):
    st.metric("Worst stress loss", usd(c["worst_stress_usd"]))
if c.get("correlation_spike"):
    st.warning(f"Correlation spike: max pairwise correlation {c['max_correlation']:.2f}")
for warning in c.get("warnings", []):
    st.caption(warning)
_ttl = float(cfg["state_ttl_seconds"])
_remaining = max(0.0, _ttl - (time.time() - float(r.get("state_ts", time.time()))))
st.caption(f"TOCTOU approval state: {_remaining:.0f}s remaining of {_ttl:.0f}s "
           f"(hash {str(r.get('state_hash', ''))[:12]}…) — re-analyse to refresh quotes")

st.subheader("Portfolio allocation")
bar_col, donut_col = st.columns([3, 2])
allocation_bar, allocation_donut = _allocation_charts(c["weights"])
bar_col.altair_chart(
    allocation_bar,
    alt="Portfolio weights by holding, coloured by asset class with percentage labels",
)
donut_col.altair_chart(
    allocation_donut,
    alt="Portfolio weights grouped into equities, ETFs, crypto and stablecoins",
)

st.subheader("Stress and correlation")
stress_col, correlation_col = st.columns(2)
stress_chart = _stress_chart(c.get("stress_pnl"))
if stress_chart is not None:
    stress_col.altair_chart(
        stress_chart,
        alt="Stress losses by scenario, coloured amber to crimson by severity",
    )
else:
    stress_col.caption("No stress scenarios available for this portfolio.")
correlation_chart = _correlation_chart(c.get("correlation_matrix"))
if correlation_chart is not None:
    correlation_col.altair_chart(
        correlation_chart,
        alt="Pairwise correlations between risk assets, with the highest clusters brightest",
    )
else:
    correlation_col.caption("Pairwise correlations need at least two risk assets.")

st.subheader("Evidence (Tavily)")
st.caption("Untrusted external copy is quarantined before it reaches the advisor.")
for ev in sorted(r["evidence"], key=lambda item: not item["quarantined"]):
    _evidence_card(ev)

st.subheader("Candidate plans (all numbers computed by code)")
plan_columns = st.columns(len(r["plans"]))
for column, plan in zip(plan_columns, r["plans"]):
    with column.container(border=True, key=f"plan-{str(plan['id']).lower()}"):
        _plan_card(plan, plan["id"] == adv["recommended_id"])

rec = next(p for p in r["plans"] if p["id"] == adv["recommended_id"])
st.caption(f"Transaction cost drag on recommended plan: {usd(rec['cost_usd'])} "
           f"({rec['transaction_cost_bps']:.1f} bps) · CF CVaR cut per cost bp: "
           f"{rec['net_risk_reduction_per_bps']:.1f}")
st.success(f"Recommended: **{adv['recommended_id']}** (source: {adv['source']})")
st.write(adv["summary"])
if adv.get("unverified_numbers"):
    st.warning(f"Numbers in the AI text not found in computed metrics: {adv['unverified_numbers']}")
if adv.get("note"): st.info(adv["note"])
for o in adv["per_option"]:
    with st.expander(f"{o['id']}: pros / cons"):
        st.write("Pros:", o["pros"]); st.write("Cons:", o["cons"]); st.write("Evidence:", o["evidence_ids"])
st.write("**What would change my mind:**", adv["what_would_change_my_mind"])

st.subheader("Approve → Tripwire → paper execution")
st.caption("Firewall verdict legend")
st.markdown(
    '<div class="sentinel-legend">'
    + _status_pill("ALLOW", "allow")
    + _status_pill("REDUCE / STAGED", "warn")
    + _status_pill("BLOCK / QUARANTINED", "block")
    + '</div>',
    unsafe_allow_html=True,
)
choice = st.selectbox("Plan to execute", [p["id"] for p in r["plans"]], index=[p["id"] for p in r["plans"]].index(adv["recommended_id"]))
st.caption(f"Audit chain (HMAC + hash links): {'✅ verified' if audit.verify_chain(DB) else '❌ TAMPERED'} · rows: {len(audit.rows(DB))}")
if st.button("✅ I approve this plan"):
    verdicts = approve_and_execute(r, choice, DB, human_approval_ts=time.time())
    st.markdown(
        '<div class="sentinel-verdicts">' + "".join(_verdict_row(x) for x in verdicts) + '</div>',
        unsafe_allow_html=True,
    )
    st.caption(f"Audit chain intact: {audit.verify_chain(DB)}")

if st.button("Run walk-forward backtest (synthetic data)"):
    bt = backtest.run()
    st.write(f"TRIM reduced forward drawdown in {bt['dd_reduced_pct']:.0%} of {bt['windows']} windows; "
             f"avg drawdown {bt['avg_dd_hold']:.1%} → {bt['avg_dd_trim']:.1%}; avg return difference {bt['avg_ret_diff']:+.2%}.")
    st.dataframe(pd.DataFrame(bt["rows"]), alt="Walk-forward backtest results by window")
