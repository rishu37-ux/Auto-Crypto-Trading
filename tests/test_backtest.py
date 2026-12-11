"""Feature 8: backtest."""
import asyncio

import pytest

from app.backtest import aggregate_daily, parse_csv, run_backtest, simulate_plan
from app.brokers.paper import PaperBroker

H = 3600


def c(t, o, h, l, cl):
    return {"t": t * H, "o": o, "h": h, "l": l, "c": cl}


def test_sl_sl_target():
    cs = [c(0, 98, 99, 97, 98), c(1, 98, 100, 97, 99),   # entry 100
          c(2, 99, 99, 94, 95),                           # SL 1
          c(3, 96, 101, 96, 100),                         # entry 2
          c(4, 100, 100, 94, 95),                         # SL 2
          c(5, 96, 101, 96, 100),                         # entry 3
          c(6, 100, 111, 99, 110)]                        # TARGET
    r = simulate_plan("BUY", 100, 95, 110, cs, qty=1)
    assert [t["outcome"] for t in r["trades"]] == ["STOPLOSS", "STOPLOSS", "TARGET"]
    assert r["pnl"] == pytest.approx(-5 - 5 + 10)


def test_same_candle_sl_and_tp_is_sl():
    cs = [c(0, 98, 99, 97, 98), c(1, 99, 112, 94, 100)]
    r = simulate_plan("BUY", 100, 95, 110, cs, qty=1)
    assert r["trades"][0]["outcome"] == "STOPLOSS"


def test_max_three_and_fees():
    cs = [c(0, 98, 99, 97, 98)]
    for i in range(1, 9):
        cs.append(c(2 * i - 1, 96, 100.5, 96, 100))
        cs.append(c(2 * i, 100, 100, 94, 95))
    r = simulate_plan("BUY", 100, 95, 110, cs, qty=1, fee_pct=0.1)
    assert len(r["trades"]) == 3
    assert r["trades"][0]["pnl"] == pytest.approx(-5 - 0.1 - 0.095)


def test_entry_expiry():
    cs = [c(i, 98, 99, 97, 98) for i in range(30)] + [c(30, 99, 101, 99, 100)]
    assert simulate_plan("BUY", 100, 95, 110, cs, qty=1, valid_hours=24)["trades"] == []


def test_sell_gap_fill_at_open():
    cs = [c(0, 102, 103, 101, 102), c(1, 97, 98, 96, 97), c(2, 97, 97, 89, 90)]
    r = simulate_plan("SELL", 100, 105, 90, cs, qty=1)
    t = r["trades"][0]
    assert t["entry"] == 97 and t["outcome"] == "TARGET" and t["exit"] == 90


def test_aggregate_daily():
    hs = [{"t": 86400 + i * H, "o": 10 + i, "h": 11 + i, "l": 9 + i, "c": 10.5 + i} for i in range(24)]
    d = aggregate_daily(hs)
    assert len(d) == 1 and d[0]["o"] == 10 and d[0]["h"] == 34 and d[0]["l"] == 9 and d[0]["c"] == 33.5


def test_parse_csv_formats():
    text = "time,open,high,low,close\n2026-01-01T00:00:00Z,1,2,0.5,1.5\n1767229200000,1.5,3,1,2\n"
    out = parse_csv(text)
    assert out[0]["t"] == 1767225600 and out[1]["t"] == 1767229200 and out[1]["h"] == 3


def test_full_backtest_on_paper_data():
    hourly = asyncio.run(PaperBroker({"BTCUSDT": 100000}).get_candles("BTCUSDT", "1h", 24 * 60))
    res = run_backtest(hourly, mode="auto", risk=10)
    s = res["summary"]
    assert s["days"] > 30
    assert s["trades"] >= s["plans_triggered"]
    for p in res["plans"]:
        assert len(p["trades"]) <= 3
        outs = [t["outcome"] for t in p["trades"]]
        assert "TARGET" not in outs[:-1]        # target ke baad koi trade nahi
    # risk 10 => har SL ka loss ~10 (+fees)
    sls = [t["pnl"] for p in res["plans"] for t in p["trades"] if t["outcome"] == "STOPLOSS"]
    assert all(-12.5 < x < -9.9 for x in sls if x > -13)


def test_needs_data():
    with pytest.raises(ValueError):
        run_backtest([c(i, 1, 1, 1, 1) for i in range(10)])
