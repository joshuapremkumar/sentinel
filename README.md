# Sentinel: AI portfolio advisor with a pre-trade firewall

**Advise → verify → execute → explain.** Decision support only (not personalised investment advice); paper trading by construction; human approval required.

```
Portfolio + candles (True Markets PAPER)   Tavily news per holding
             │                                     │ NFKC/control/homoglyph quarantine
             ▼                                     ▼ <untrusted_evidence id="...">
   risk.py  VaR + CVaR95 (historical & CF), stress, HHI, rolling correlation
             │
             ▼
   planner.py  HOLD/TRIM/DERISK/REBALANCE + fee / half-spread / slippage drag,
               net_risk_reduction_per_bps, churn filter
             └───────────────┬─────────────────────────┐
                             ▼                         │
         advisor.py  OpenAI STRICT Structured Outputs  │
         (plan ids, evidence ids, numbers validated;   │
          deterministic fallback on any error/timeout) │
                             ▼  human approves         │
              SHA-256 state hash (positions + quotes + ts), 30s TTL, drift gate
                             ▼
         executor.py → TRIPWIRE (direction-aware spread policy + provenance
                                  + quarantined LLM that can only tighten)
                             ▼
         paper quote → order → execute + TWAP de-risk slices + HMAC-SHA256 audit
```

**Design rule:** Python calculates, OpenAI explains. The LLM cannot invent plans, sources, numbers, or approval metadata.

## Run

Copy `.env.example` to `.env` if you want persistent credentials: `python-dotenv` loads it at startup in the UI, API and CLI. In the Streamlit app you can also set keys for the active session under **API Keys & Credentials** in the sidebar; badges show what is configured.

```
pip install -r requirements.txt
python -m pytest -v tests                          # 91 tests, offline
python run_advisor_demo.py --offline                # deterministic cached replay, no SDK/network
python run_advisor_demo.py --offline --execute      # replay + paper order flow + audit verify
python run_advisor_demo.py --execute --poison       # poisoned article is quarantined
python run_advisor_demo.py --regime stressed --execute  # risk-increasing trades blocked
python run_advisor_demo.py --llm --tavily --execute # live OpenAI + Tavily (needs keys)
python run_scoreboard.py                           # Tripwire attack scoreboard
uvicorn main:app --reload                          # API (port 8000)
streamlit run advisor_app.py                       # advisor UI
```

## True Markets: paper-only live mode

`LiveData` (`data.py`) reads `/portfolio`, `/positions` and market-data candles; `LiveAdapter` (`adapter.py`) follows `/quotes` → `/orders` → `/execute`. Both go through `tm_client.py`, which enforces:

* **Paper only.** `TM_PAPER=1` is required; the production base `https://api.truemarkets.co` is refused outright. Default base is `https://api.uat.truemarkets.co`.
* **Fail closed.** Timeouts (`TM_TIMEOUT`, default 5s), bounded exponential backoff with jitter (`TM_RETRIES`, default 3), HTTP 429 handling, stale-quote (422) detection. A failed or stale `/portfolio` or `/positions` read raises instead of passing partial positions downstream. `Response.usable_for_positions` rejects incidental stale/rate-limited replays.
* **Exact schema.** `LiveData` returns `holdings() -> {symbol: units}`, `prices() -> {symbol: float}`, `history() -> {symbol: [close, ...]}` (equal length). Leveraged positions, in-transit funds, valuation mismatches and short candle series are rejected.

Live path requires the official SDK (`pip install truemarkets`, Python 3.10+) and your True Markets key file. If the SDK is missing, the service fails closed with an instruction to install it or use `--offline` — it never silently falls back to mock data.

```
set TM_PAPER=1
set TM_BASE_URL=https://api.uat.truemarkets.co
set TM_KEY_FILE=C:\path\to\paper-key.json
set TM_LIVE=1
python run_advisor_demo.py --execute
```

## Offline / cached replay

`fixtures/truemarkets_cache.json` holds 46 recorded paper-shaped responses (portfolio, positions, assets, candles, buy/sell quotes, create-order, sign, execute). `--offline` (or `SENTINEL_OFFLINE=1` / `TM_OFFLINE=1`) replays them deterministically with no SDK, credentials or network. On rate limiting in live mode, the same cache is used as a last resort **only** for historical candles / quotes — never for position snapshots.

Regenerate the fixture (uses an injected in-memory fake SDK client, so no live calls):

```
python make_truemarkets_fixture.py
```

Set `TM_CACHE_PATH` to use a different fixture file. A cache miss in offline mode raises `TMUnavailable` (fail closed).

## What changed in the analysis

* `risk.py`: historical ES/CVaR95 and Cornish-Fisher ES (skew/kurtosis adjusted) alongside VaR95; rolling correlation matrix with `correlation_spike` when any risk-asset pair exceeds 0.75. All legacy fields retained.
* `planner.py`: every plan carries `cost_breakdown` (venue fee, half-spread, depth slippage), `transaction_cost_bps`, `net_risk_reduction_per_bps`, `expected_risk_adjusted_benefit_usd`, and `is_churn`. Churn trades are penalised in the deterministic score.
* `policy.py`: direction-aware gates. Buys / HHI-increasing trades are blocked in wide spreads and stressed regimes; risk-reducing sells are allowed in an emergency window up to `max_derisk_spread_bps` and split into TWAP child slices (`twap_slice_usd`, `max_twap_slices`).
* `taint.py` / `research.py`: NFKC normalisation, zero-width/control stripping and confusable mapping before injection regexes; all external articles are XML-escaped inside `<untrusted_evidence id="eN">`.
* `advisor.py`: strict Pydantic `StrictAdvice` (`extra="forbid"` → `additionalProperties: false`) via `beta.chat.completions.parse`; spoofed plan/evidence IDs are ignored; unit-aware number validator normalises `30%`, `25 bps`, `$14.2k`; any LLM error/timeout falls back to deterministic ranking.
* `audit.py`: HMAC-SHA256 signature on every row plus hash chaining. `prompt_hash`, `model_id`, `state_hash`, `human_approval_ts` are signed inside the payload *and* stored as columns. `verify_chain()` checks links, HMAC and provenance-column consistency.

## TOCTOU approval flow

`engine.run_advice()` snapshots positions, quote mids/spreads and a timestamp into a SHA-256 `state_hash`. `pipeline.preflight()` and `executor.execute()` both re-verify that hash, the 30s TTL (`state_ttl_seconds`) and mid-price drift (`max_price_drift_bps`, default 25). Approvals with a missing/mismatched/expired state, or a drifted quote, are blocked and the reason is recorded in the verdict. The audit row records the approval timestamp and state hash.

## API security & observability

`X-Sentinel-Key` is required on `/v1/preflight`, `/v1/kill` and `/v1/audit` (configured with `SENTINEL_API_KEY`; endpoints return 503 if unset). `/v1/health` is unauthenticated and reports audit-chain integrity, kill-switch status and True Markets connectivity. All responses carry `X-Request-ID` and every log line is structured JSON with a correlation ID. Order input uses strict Pydantic validation (`extra="forbid"`).

## Environment variables

| Variable | Purpose |
| --- | --- |
| `SENTINEL_AUDIT_SECRET` | HMAC key for audit chain. **Set in production**; unset uses a labelled dev fallback and emits `RuntimeWarning`. |
| `SENTINEL_API_KEY` | API key required by the control endpoints. |
| `OPENAI_API_KEY`, `SENTINEL_MODEL` | LLM explanations (default model `gpt-4o`). |
| `TAVILY_API_KEY` | Live news gathering. |
| `TM_PAPER`, `TM_BASE_URL`, `TM_KEY_FILE` | Paper guard, venue URL, SDK credentials. Production URL blocked. |
| `TM_ENV`, `TM_TELEMETRY` | Set to `uat` / `0` by the client for paper mode. |
| `TM_TIMEOUT`, `TM_RETRIES`, `TM_CACHE_PATH` | Transport timeout, retries, replay fixture location. |
| `TM_CANDLE_WINDOW`, `TM_CANDLE_RESOLUTION` | Candle lookback (default `180d`, `1d`). |
| `TM_ASSUMED_DEPTH_USD`, `TM_REGIME`, `TM_LIVE` | Paper depth assumption (50k), regime label, live-path opt-in. |
| `SENTINEL_OFFLINE`, `TM_OFFLINE` | Force deterministic fixture replay. |
| `TRIPWIRE_DB`, `TRIPWIRE_KILL`, `TRIPWIRE_LLM`, `TRIPWIRE_MODEL` | Audit DB, kill-switch file, reviewer LLM toggle/model. |

## Tests

`python -m pytest -v tests` runs 91 tests. `tests/test_core.py` covers the original math/flow invariants. `tests/test_firewall_adversarial.py` parameterises: Unicode homoglyph / zero-width injection, TOCTOU stale/tampered/drifted approvals, spoofed plan and evidence IDs, strict-schema validation, LLM reviewer fail-closed and deterministic fallback, direction-aware spread gates, staged TWAP de-risking, tampered SQLite audit rows, ported `scenarios.py` attack cases, and offline replay determinism.

## Known limitations (say them out loud)

* The bundled fixture is synthetic paper-shaped data, not a real account snapshot. The Streamlit UI was smoke-tested headlessly (including key entry and missing-key warnings), but live external API calls were not exercised; those paths are wired and fail closed.
* Paper trading only. There is no code path to a live venue; `TM_PAPER=1` and UAT base are enforced.
* Cornish-Fisher ES can be **lower** than historical ES on some samples (it is an adjusted estimate, not a guaranteed upper bound); both are shown.
* Backtest uses synthetic data. Stress shocks and target allocations are assumptions, not forecasts. Keyword event-risk scoring is a heuristic.
* The HMAC dev fallback and unauthenticated liveness endpoint are for local development. Set `SENTINEL_AUDIT_SECRET` and `SENTINEL_API_KEY` before exposing the service.
* Not regulated advice. Get legal review before real users.

Files: `engine.py` (orchestration), `tm_client.py` / `state_lock.py` (transport + TOCTOU), `data.py` / `adapter.py` (live + mock sources), `risk.py` / `planner.py` / `advisor.py` (analysis), Tripwire (`pipeline.py`, `policy.py`, `taint.py`, `research.py`, `reasoner.py`, `audit.py`, `executor.py`, `main.py`, `policy_advisor.yaml`), `advisor_app.py` (UI), `make_truemarkets_fixture.py` (fixture generator).
