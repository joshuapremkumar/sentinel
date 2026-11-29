import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import yaml
import risk, planner, advisor, research, audit
from adapter import PRICES, MockAdapter
from data import SUPPORTED, MockData
from engine import run_advice, approve_and_execute

ROOT = Path(__file__).resolve().parents[1]

UNIVERSE = {"NVDA", "TSLA", "AAPL", "MSFT", "GOOGL", "SPY", "BTC", "ETH", "SOL", "USDC"}


def test_weights_sum_to_one():
    d = MockData(); w = risk.weights(d.holdings(), d.prices())
    assert abs(sum(w.values()) - 1) < 1e-9
    assert UNIVERSE <= set(w)
    assert max(w, key=w.get) == "NVDA" and w["NVDA"] > 0.3


def test_stress_math():
    h, p = {"NVDA": 10, "USDC": 1000}, {"NVDA": 100.0, "USDC": 1.0}
    assert abs(risk.stress(h, p)["NVDA_earnings_gap_-12%"] + 120) < 1e-6


def test_expanded_universe_is_configured():
    with open("policy_advisor.yaml") as f:
        cfg = yaml.safe_load(f)
    assert UNIVERSE <= set(cfg["allowed_symbols"])
    for targets in planner.TARGETS.values():
        assert UNIVERSE <= set(targets)
        assert abs(sum(targets.values()) - 1) < 1e-9
    for shock in risk.STRESS.values():
        assert UNIVERSE <= set(shock)


def test_expanded_prices_and_offline_fixture():
    assert UNIVERSE <= set(PRICES)
    assert UNIVERSE <= set(SUPPORTED)
    doc = json.loads((ROOT / "fixtures" / "truemarkets_cache.json").read_text(encoding="utf-8"))
    ops = {(e["namespace"], e["op"]) for e in doc["entries"].values()}
    assert {("gateway", "create_order"), ("gateway", "execute_order"),
            ("sign", "sign_turnkey"), ("marketdata", "get_candles")} <= ops
    candle_symbols = {
        str(e.get("params", {}).get("symbol", "")).upper()
        for e in doc["entries"].values() if e["op"] == "get_candles"
    }
    assert UNIVERSE <= candle_symbols


def test_mock_news_covers_new_equities():
    symbols = ["AAPL", "MSFT", "GOOGL", "SPY"]
    evidence = research.gather(symbols)
    assert {e["symbol"] for e in evidence} == set(symbols)
    assert all(e["mock"] and not e["quarantined"] for e in evidence)


def test_plans_reduce_stress():
    d = MockData(); cur = risk.metrics(d.holdings(), d.prices(), d.history())
    plans = planner.build_plans(d.holdings(), d.prices(), d.history(), "balanced", MockAdapter())
    assert all(p["metrics"]["worst_stress_usd"] <= cur["worst_stress_usd"] + 1e-6 for p in plans if p["id"] != "HOLD")


def test_injection_quarantined():
    ev = research.gather(["NVDA"], poison=True)
    assert any(e["quarantined"] for e in ev) and not all(e["quarantined"] for e in ev)


def test_unverified_numbers_flagged():
    d = MockData(); cur = risk.metrics(d.holdings(), d.prices(), d.history())
    plans = planner.build_plans(d.holdings(), d.prices(), d.history(), "balanced", MockAdapter())
    assert advisor.unverified_numbers("You will earn 9,876 dollars", plans, cur) == ["9,876"]


def test_tripwire_blocks_in_stressed_market():
    r = run_advice(regime="stressed"); db = os.path.join(tempfile.mkdtemp(), "t.db")
    res = approve_and_execute(r, "DERISK", db)
    assert all(x["decision"] == "block" for x in res) and audit.verify(db)


def test_advisor_normal_flow():
    r = run_advice(); db = os.path.join(tempfile.mkdtemp(), "t.db")
    res = approve_and_execute(r, r["advice"]["recommended_id"], db)
    assert res and all(x["decision"] != "block" for x in res)
