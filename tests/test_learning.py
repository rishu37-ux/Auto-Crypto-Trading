import asyncio
import json
import time

import pytest

from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.learning import LearningSystem, tune
from app.memory import BrainMemory


def run(coro):
    return asyncio.run(coro)


def add(ls, tid, r, mode="shark", closed_at=None, **f):
    feats = {"symbol": "BTCUSDT", "side": "BUY", "trade_no": 1, "r": r,
             "outcome": "TARGET" if r > 0 else "STOPLOSS", **f}
    ls.m._exec("INSERT INTO journal (trade_id, plan_id, mode, closed_at, outcome, r, features) VALUES (?,?,?,?,?,?,?)",
               (tid, tid, mode, closed_at or time.time(), feats["outcome"], r, json.dumps(feats)))


def seed_trend(ls, mode="shark"):
    """Trend ke ulta trades haarte hain, trend ke saath jeette hain."""
    tid = 0
    for i in range(10):
        tid += 1
        add(ls, tid, -1.0 if i < 8 else 0.5, mode, trend_aligned=False)
    for i in range(10):
        tid += 1
        add(ls, tid, 2.0 if i < 7 else -1.0, mode, trend_aligned=True)


def test_journal_record_computes_r_and_mfe():
    async def t():
        b = PaperBroker({"BTCUSDT": 98.0})
        eng = Engine(BrainMemory(":memory:"), b, 0)
        eng.learner = LearningSystem(eng.m, {"learn_from": "all"})
        plan = await eng.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1.0, max_trades=1)
        assert json.loads(eng.m.get_plan(plan["id"])["context"])["rr"] == 2.0
        for p in (100, 104, 99, 95):
            b.set_price("BTCUSDT", p)
            await eng.tick()
        rows = eng.learner.journal()
        assert len(rows) == 1
        x = rows[0]
        assert x["outcome"] == "STOPLOSS" and x["r"] == pytest.approx(-1.0)
        assert x["mfe_r"] == pytest.approx(0.8)   # best 104 = 0.8R
        assert x["trade_no"] == 1 and x["smart_exit"] is False
    run(t())


def test_paper_trades_ignored_by_default():
    ls = LearningSystem(BrainMemory(":memory:"), {})
    seed_trend(ls, mode="paper")
    assert ls.journal() == []
    assert ls.learn() == {}
    ls.settings["learn_from"] = "all"
    assert len(ls.journal()) == 20


def test_learn_finds_mistake_and_positive():
    ls = LearningSystem(BrainMemory(":memory:"), {})
    seed_trend(ls)
    new = ls.learn()
    assert "trend_aligned:trend ke ulta" in new
    assert new["trend_aligned:trend ke ulta"]["kind"] == "mistake"
    assert new["trend_aligned:trend ke saath"]["kind"] == "positive"
    assert ls.learn() == {}  # dobara: kuch naya nahi


def test_too_few_samples_no_lessons():
    ls = LearningSystem(BrainMemory(":memory:"), {})
    for i in range(6):
        add(ls, i + 1, -1.0, trend_aligned=False)
    assert ls.learn() == {}


def test_status_preserved_and_rule_blocks_plan():
    async def t():
        b = PaperBroker({"BTCUSDT": 98.0})
        eng = Engine(BrainMemory(":memory:"), b, 0)
        eng.learner = LearningSystem(eng.m, {})
        seed_trend(eng.learner)
        eng.learner.learn()
        key = "trend_aligned:trend ke ulta"
        eng.learner.set_status(key, "enforced")
        with pytest.raises(ValueError):
            eng.learner.set_status("trend_aligned:trend ke saath", "enforced")  # positive ko rule nahi
        eng.learner.learn()
        assert {L["key"]: L["status"] for L in eng.learner.lessons()}[key] == "enforced"
        # paper candles ka trend dekho, ulta side choose karo
        ctx, _ = await eng.assess("BTCUSDT", "BUY", 100, 95, 110)
        side = "BUY" if ctx["trend_aligned"] is False else "SELL"
        e, sl, tp = (100, 95, 110) if side == "BUY" else (100, 105, 90)
        with pytest.raises(ValueError, match="rule"):
            await eng.create_plan("BTCUSDT", side, e, sl, tp, 1.0)
        good = "SELL" if side == "BUY" else "BUY"
        e, sl, tp = (100, 95, 110) if good == "BUY" else (100, 105, 90)
        plan = await eng.create_plan("BTCUSDT", good, e, sl, tp, 1.0)
        assert any("Achha pattern" in m["text"] for m in plan["coach"]["messages"])
        eng.learner.set_status(key, "dismissed")
        assert key not in [L["key"] for L in eng.learner.lessons()]
    run(t())


def test_learning_off_no_coach():
    ls = LearningSystem(BrainMemory(":memory:"), {"learning_mode": "off"})
    seed_trend(ls)
    assert ls.coach({"trend_aligned": False})["messages"] == []


def test_gave_back_process_lesson():
    ls = LearningSystem(BrainMemory(":memory:"), {})
    for i in range(10):
        add(ls, i + 1, -1.0, mfe_r=1.5 if i < 5 else 0.2)
    new = ls.learn()
    assert "process:gave_back" in new
    msgs = ls.coach({"smart_exit": False})["messages"]
    assert any("Profit dikha" in m["text"] for m in msgs)
    assert not any("Profit dikha" in m["text"] for m in ls.coach({"smart_exit": True})["messages"])


def test_daily_review_once_per_day():
    ls = LearningSystem(BrainMemory(":memory:"), {})
    day = 1_700_006_400.0  # 00:00 UTC
    add(ls, 1, 2.0, closed_at=day + 3600, trend_aligned=True)
    add(ls, 2, -1.0, closed_at=day + 7200, trend_aligned=False, mfe_r=1.2)
    add(ls, 3, -1.0, closed_at=day + 90000)  # agla din
    rv = ls.daily_review(day)
    assert rv["trades"] == 2 and rv["total_r"] == pytest.approx(1.0)
    assert "trend ke ulta" in rv["text"] and "wapas de diya" in rv["text"]
    assert ls.daily_review(day) is None
    assert len(ls.reviews()) == 1


def test_tuner_walk_forward_on_paper_data():
    b = PaperBroker({"BTCUSDT": 50000.0})
    hourly = run(b.get_candles("BTCUSDT", "1h", 200 * 24))
    res = tune(hourly, {"rr": 2.0, "atr_mult": 1.0, "valid_hours": 24})
    assert res["tested"] == 36
    assert res["current"]["rr"] == 2.0
    assert isinstance(res["recommend"], bool) and res["verdict"]
    if res["recommend"]:
        assert res["best"]["test"]["r_per_plan"] > res["current"]["test"]["r_per_plan"]


def test_engine_daily_review_runs_from_tick():
    async def t():
        b = PaperBroker({"BTCUSDT": 98.0})
        eng = Engine(BrainMemory(":memory:"), b, 0)
        eng.learner = LearningSystem(eng.m, {})
        add(eng.learner, 1, 2.0, closed_at=eng.day_start() - 3600)
        await eng.tick()
        assert eng.learner.reviews()[0]["data"]["trades"] == 1
        await eng.tick()
        assert len(eng.learner.reviews()) == 1
    run(t())
