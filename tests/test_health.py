import asyncio

from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.health import EDGES, NODES, check, end_to_end
from app.learning import LearningSystem
from app.memory import BrainMemory


def run(c):
    return asyncio.run(c)


def test_end_to_end_dry_run_passes_and_leaves_real_memory_alone():
    real = BrainMemory(":memory:")
    r = run(end_to_end())
    assert r["ok"], r
    assert r["outcomes"] == ["STOPLOSS", "TARGET"]
    assert real.recall(limit=10) == []


def test_graph_is_consistent():
    ids = {n[0] for n in NODES}
    assert all(a in ids and b in ids for a, b, _ in EDGES)
    linked = {a for a, _, _ in EDGES} | {b for _, b, _ in EDGES}
    assert ids == linked  # koi agent akela nahi


def test_check_flags_stopped_engine_and_broken_broker():
    class Broken(PaperBroker):
        async def get_ltp(self, symbol):
            raise RuntimeError("network down")

    async def t():
        m = BrainMemory(":memory:")
        e = Engine(m, Broken(), 1)
        res = await check(e, LearningSystem(m, {}), config={})
        by = {n["id"]: n for n in res["nodes"]}
        assert by["Engine"]["status"] == "down"          # loop start nahi kiya
        assert by["Broker"]["status"] == "down" and "network down" in by["Broker"]["detail"]
        assert by["Notifier"]["status"] == "idle"         # Telegram set nahi = galti nahi
        assert by["Memory"]["status"] == "ok"
        bad = [x for x in res["edges"] if x["from"] == "OrderAgent" and x["to"] == "Broker"][0]
        assert bad["status"] == "down" and "Broker" in bad["why"]
        assert res["e2e"]["ok"] and res["summary"]["down"] >= 2

        e2 = Engine(m, PaperBroker(), 1)
        e2.start()
        await e2.tick()
        res = await check(e2, None, config={})
        assert {n["id"]: n for n in res["nodes"]}["Engine"]["status"] == "ok"
        await e2.stop()
    run(t())
