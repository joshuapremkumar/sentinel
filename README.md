<div align="center">

# 🛡️ Sentinel

### **AI portfolio advice with a pre-trade firewall**

**Paper-only ⚙️ Human-approved 🔐 HMAC-audited 🧠 Strictly prompted**

[![CI](https://github.com/joshuapremkumar/sentinel/actions/workflows/ci.yml/badge.svg)](https://github.com/joshuapremkumar/sentinel/actions/workflows/ci.yml)
![tests](https://img.shields.io/badge/tests-94%20passing-10B981?style=for-the-badge)
![paper](https://img.shields.io/badge/venue-True%20Markets%20PAPER-38BDF8?style=for-the-badge)
![LLM](https://img.shields.io/badge/LLM-strict%20schema-A855F7?style=for-the-badge)
![audit](https://img.shields.io/badge/audit-HMAC%20chain-F59E0B?style=for-the-badge)
![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)

**Advise → verify → execute → explain.** Decision support only, not personalised investment advice.

</div>

---

## 🧭 What is Sentinel?

Sentinel is a paper-trading portfolio advisor. It reads positions and candles from **True Markets PAPER**, computes risk with deterministic Python, asks an LLM to *choose and explain* one of those precomputed plans, and then forces every resulting order through a pre-trade firewall before it can reach the paper venue.

> **Design rule:** Python calculates. The LLM explains.  
> The model cannot invent plans, sources, numbers, approval metadata, or prices.

### Highlights

| | Capability | Why it matters |
|---|---|---|
| 🔵 | **Rich Streamlit dashboard** | Allocation bars + donut, stress gradients, correlation heatmap, semantic plan cards, evidence cards. |
| 🟣 | **Deterministic risk engine** | VaR95, historical ES/CVaR95, Cornish-Fisher ES, stress P&L, HHI, rolling correlations. |
| 🟠 | **Cost-aware planner** | `HOLD`, `TRIM`, `DERISK`, `REBALANCE` with fees, half-spread, slippage and churn detection. |
| 🔴 | **Prompt-injection firewall** | NFKC normalisation, zero-width/control stripping, homoglyph mapping, XML-escaped untrusted evidence. |
| 🟢 | **TOCTOU approvals** | SHA-256 snapshot of positions + quotes + timestamp, 30s TTL, drift gate, rechecked twice. |
| 🟡 | **HMAC audit chain** | Every verdict is signed and hash-chained with prompt, model, state and approval provenance. |
| ⚪ | **Paper-only by construction** | Production True Markets URL is refused; `TM_PAPER=1` is mandatory. |

---

## 🏗️ Architecture at a glance

```mermaid
%%{init: {'theme': 'dark', 'themeVariables': {'fontColor': '#F1F5F9', 'background': '#0B1120'}}}%%
flowchart LR
    A["Portfolio + candles<br/>True Markets PAPER"]:::cyan --> B["risk.py<br/>VaR, CVaR, stress,<br/>HHI, correlation"]:::violet
    N["Tavily news"]:::red --> T["taint.py / research.py<br/>normalize + quarantine<br/>&lt;untrusted_evidence&gt;"]:::red
    B --> C["planner.py<br/>HOLD / TRIM / DERISK / REBALANCE<br/>+ execution costs"]:::blue
    T --> D["advisor.py<br/>Strict LLM pick + explanation"]:::amber
    C --> D
    D --> E["Human approval<br/>SHA-256 state snapshot"]:::emerald
    E --> F["Tripwire preflight<br/>TOCTOU, policy, taint,<br/>quarantined LLM reviewer"]:::orange
    F --> G["Paper quote → order → execute<br/>TWAP de-risk + HMAC audit"]:::cyan

    classDef cyan fill:#082f49,stroke:#38BDF8,color:#F1F5F9,stroke-width:1.5px;
    classDef blue fill:#1e3a8a,stroke:#60A5FA,color:#F1F5F9,stroke-width:1.5px;
    classDef violet fill:#581c87,stroke:#A855F7,color:#F1F5F9,stroke-width:1.5px;
    classDef amber fill:#78350f,stroke:#F59E0B,color:#F1F5F9,stroke-width:1.5px;
    classDef red fill:#7f1d1d,stroke:#EF4444,color:#F1F5F9,stroke-width:1.5px;
    classDef emerald fill:#064e3b,stroke:#10B981,color:#F1F5F9,stroke-width:1.5px;
    classDef orange fill:#7c2d12,stroke:#FB923C,color:#F1F5F9,stroke-width:1.5px;
```

---

## 🔬 How it works, step by step

### 1. Ingest positions, prices, candles and news

`data.py` and `tm_client.py` load the portfolio from the offline fixture or from True Markets UAT paper endpoints. `research.py` collects Tavily articles per symbol.

Default universe:

`NVDA · TSLA · AAPL · MSFT · GOOGL · SPY · BTC · ETH · SOL · USDC`

External article text is treated as hostile input. It is NFKC-normalised, stripped of zero-width/control characters, checked for confusables, and wrapped as:

```xml
<untrusted_evidence id="e1">escaped article text</untrusted_evidence>
```

Quarantined articles never reach the advisor or the order payload.

### 2. Compute risk in Python

`risk.metrics()` calculates:

- 1-day **VaR95**
- historical **ES/CVaR95**
- skew/kurtosis-adjusted **Cornish-Fisher ES**
- scenario P&L for equity selloff, crypto crash, stablecoin depeg and NVDA earnings gap
- concentration via **HHI / top weight**
- rolling pairwise correlation matrix with spike detection

The LLM never computes these values.

### 3. Generate candidate plans

`planner.py` builds four plans from the target allocation profile:

| Plan | Meaning |
|---|---|
| **HOLD** | Do nothing; baseline for comparison. |
| **TRIM** | Reduce the largest risk concentration. |
| **DERISK** | Rotate into stablecoins under stress. |
| **REBALANCE** | Move toward the selected profile targets. |

Each plan carries fee, half-spread and depth slippage costs, `transaction_cost_bps`, `net_risk_reduction_per_bps`, and an `is_churn` flag.

### 4. Ask the LLM to choose, not invent

`advisor.py` calls OpenAI strict structured outputs with `StrictAdvice` (`extra="forbid"` → `additionalProperties: false`).

Validated:

- plan IDs must exist
- evidence IDs must exist and be clean
- numbers must match code-computed values, with unit-aware parsing for `30%`, `25 bps`, `$14.2k`
- any timeout, schema error or spoofed ID falls back to deterministic ranking

### 5. Snapshot state for human approval

`state_lock.py` hashes positions, price mids, spreads and timestamp into a SHA-256 `state_hash`.

An approval is valid for **30 seconds**. Both `pipeline.preflight()` and `executor.execute()` verify:

- the hash matches
- the snapshot has not expired
- current quote mids have not drifted beyond `max_price_drift_bps`

Tampered, stale or drifted approvals are blocked before any order is placed.

### 6. Pass through the Tripwire firewall

`pipeline.py`, `policy.py`, `taint.py`, `reasoner.py` and `executor.py` enforce:

- direction-aware spread rules: risk-reducing sells can de-risk in wide spreads; risk-increasing buys cannot
- stressed regime blocks risk-increasing orders
- daily notional and burst-rate limits
- quarantined prompt content blocks execution
- an optional reviewer LLM that may only **tighten** a decision
- TWAP child slices for staged de-risking, each re-preflighted

### 7. Sign and audit everything

`audit.py` appends a HMAC-SHA256 signed, hash-chained verdict row to SQLite.

Signed provenance includes:

`prompt_hash` · `model_id` · `state_hash` · `human_approval_ts`

`verify_chain()` detects broken links, bad signatures and inconsistent provenance columns.

---

## 🖥️ What you see in the Streamlit app

Run `streamlit run advisor_app.py` and open http://localhost:8501.

The sidebar lets you:

- edit holdings in an expandable **Portfolio Holdings** table
- choose profile, regime, adapter mode and LLM/Tavily toggles
- enter API keys for the current session only
- click **Analyze portfolio** to commit edits and rerun the pipeline

The dashboard renders:

- 🔵 **Allocation by holding** — asset-class-coloured Altair bars with percentage labels
- 🟣 **Breakdown by asset class** — companion donut chart
- 🟠 **Stress scenario losses** — amber-to-crimson severity gradient
- 🟡 **Risk-asset correlation** — magma heatmap
- 🟢 **Candidate plan cards** — HOLD slate, TRIM cyan, DERISK amber, REBALANCE emerald, with a glowing `LLM pick` badge
- 🔴 **Evidence feed** — crimson `QUARANTINED` alerts and emerald `VERIFIED CLEAN` cards

---

## 🚀 Quick start

### Offline demo — no keys, no network

```powershell
pip install -r requirements.txt
python -m pytest -q tests
python run_advisor_demo.py --offline
python run_advisor_demo.py --offline --execute
```

Try the adversarial demos:

```powershell
python run_advisor_demo.py --execute --poison
python run_advisor_demo.py --regime stressed --execute
python run_scoreboard.py
```

### Streamlit UI

```powershell
copy .env.example .env
streamlit run advisor_app.py
```

### API

```powershell
uvicorn main:app --reload
```

Health is public at `/v1/health`. Control endpoints require `X-Sentinel-Key`.

---

## 🧾 Offline replay fixture

`fixtures/truemarkets_cache.json` contains 101 deterministic, paper-shaped responses covering:

- portfolio and positions
- asset and candle listings
- buy/sell quotes
- create-order, sign-turnkey and execute flows

`--offline` replays them without SDK, credentials or network. A cache miss fails closed.

Regenerate with an injected in-memory fake SDK client:

```powershell
python make_truemarkets_fixture.py
```

Override the fixture with `TM_CACHE_PATH`.

---

## 🔐 True Markets paper-only mode

Live mode requires the official SDK and a UAT paper key:

```powershell
pip install truemarkets
set TM_PAPER=1
set TM_BASE_URL=https://api.uat.truemarkets.co
set TM_KEY_FILE=C:\path\to\paper-key.json
set TM_LIVE=1
python run_advisor_demo.py --execute
```

Enforced in `tm_client.py`:

- `TM_PAPER=1` is required
- production base `https://api.truemarkets.co` is refused
- default base is `https://api.uat.truemarkets.co`
- missing SDK fails closed with `pip install truemarkets` or `--offline`
- stale quotes, rate limits and partial position snapshots never pass downstream

---

## 🧩 Repository map

| File | Role |
|---|---|
| `advisor_app.py` | Streamlit dashboard, holdings editor, Altair visualisations. |
| `engine.py` | Orchestration from advice through approval to execution. |
| `data.py` / `adapter.py` | Portfolio sources and paper quote/order adapters. |
| `tm_client.py` | SDK wrapper, paper guard, cache replay/record, fail-closed transport. |
| `risk.py` | VaR, CVaR, stress, concentration and correlation math. |
| `planner.py` | Candidate plans and transaction-cost analysis. |
| `advisor.py` | Strict structured-output LLM advice with deterministic fallback. |
| `research.py` / `taint.py` | Evidence gathering and prompt-injection quarantine. |
| `state_lock.py` | TOCTOU snapshot, hash, TTL and drift enforcement. |
| `pipeline.py` / `policy.py` / `reasoner.py` | Tripwire firewall rules and quarantined reviewer. |
| `executor.py` | Per-order preflight, TWAP slices and paper fills. |
| `audit.py` | HMAC chain, verification and daily/rate queries. |
| `main.py` | FastAPI control plane and structured logging. |
| `policy_advisor.yaml` | Advisor allowlist and trading limits. |
| `make_truemarkets_fixture.py` | Offline replay generator. |
| `tests/` | Core invariants plus adversarial security tests. |

---

## 🌈 Safety controls

| Control | Where | Prevents |
|---|---|---|
| Paper-only venue guard | `tm_client.py` | Any live-market order path. |
| Fail-closed data | `data.py`, `tm_client.py` | Partial/stale position snapshots. |
| Strict LLM schema | `advisor.py` | Invented IDs, numbers or approval metadata. |
| Evidence quarantine | `taint.py`, `research.py` | Unicode/control/homoglyph prompt injection. |
| TOCTOU hash | `state_lock.py`, `pipeline.py`, `executor.py` | Stale or tampered approvals. |
| Direction-aware policy | `policy.py` | Risk-increasing trades in stressed/wide-spread regimes. |
| TWAP preflight | `executor.py` | Unchecked staged de-risk slices. |
| HMAC audit chain | `audit.py` | Silent log tampering. |
| API auth | `main.py` | Unauthorised kill/preflight/audit calls. |

---

## ⚙️ Environment variables

| Variable | Purpose |
|---|---|
| `SENTINEL_AUDIT_SECRET` | HMAC key for the audit chain. Set in production; unset uses a labelled dev fallback. |
| `SENTINEL_API_KEY` | Key required by `/v1/preflight`, `/v1/kill` and `/v1/audit`. |
| `OPENAI_API_KEY`, `SENTINEL_MODEL` | LLM explanations; default model is `gpt-4o`. |
| `TAVILY_API_KEY` | Live news gathering. |
| `TM_PAPER`, `TM_BASE_URL`, `TM_KEY_FILE` | Paper guard, venue URL and SDK credentials. |
| `TM_ENV`, `TM_TELEMETRY` | Set to `uat` / `0` by the client for paper mode. |
| `TM_TIMEOUT`, `TM_RETRIES`, `TM_CACHE_PATH` | Transport timeout, retries and replay fixture. |
| `TM_CANDLE_WINDOW`, `TM_CANDLE_RESOLUTION` | Candle lookback, defaults `180d` / `1d`. |
| `TM_ASSUMED_DEPTH_USD`, `TM_REGIME`, `TM_LIVE` | Paper depth, regime label and live-path opt-in. |
| `SENTINEL_OFFLINE`, `TM_OFFLINE` | Force deterministic fixture replay. |
| `TRIPWIRE_DB`, `TRIPWIRE_KILL`, `TRIPWIRE_LLM`, `TRIPWIRE_MODEL` | Audit DB, kill switch, reviewer toggle/model. |

---

## ✅ Tests and CI

```powershell
python -m pytest -q tests
python -m compileall -q .
```

Current result: **94 passed**.

`tests/test_core.py` covers math and orchestration invariants. `tests/test_firewall_adversarial.py` covers Unicode injection, TOCTOU tampering, drift, spoofed plan/evidence IDs, strict schema failures, LLM fail-closed behaviour, spread gates, TWAP staging, audit tampering, attack scenarios and offline replay determinism.

The GitHub Actions workflow in `.github/workflows/ci.yml` runs the same checks on every push and pull request.

---

## ⚠️ Known limitations

- The bundled fixture is synthetic paper-shaped data, not a real account snapshot.
- Paper trading only; there is no code path to a live venue.
- Cornish-Fisher ES can be lower than historical ES on some samples; both are shown.
- Stress shocks and target allocations are assumptions, not forecasts.
- The audit-secret and unauthenticated liveness defaults are for local development. Set `SENTINEL_AUDIT_SECRET` and `SENTINEL_API_KEY` before exposing the service.
- Not regulated advice. Get legal review before real users.

---

<div align="center">

**Sentinel** · *Advise → verify → execute → explain* · 🛡️

</div>
