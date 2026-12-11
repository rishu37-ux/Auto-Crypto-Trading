"""Feature 6: daily candle se setup suggestion."""
import asyncio

import pytest

from app.analysis import atr, completed, price_round, suggest
from app.brokers.paper import PaperBroker
from app.brokers.shark import parse_candles

DAY = 86400


def candles(n=25, base=100.0):
    out = []
    for i in range(n):
        c = base + i  # uptrend
        out.append({"t": i * DAY, "o": c - 0.5, "h": c + 2, "l": c - 2, "c": c})
    return out


def test_atr_simple():
    cs = [{"t": 0, "o": 10, "h": 12, "l": 8, "c": 10}, {"t": 1, "o": 10, "h": 13, "l": 9, "c": 12}]
    assert atr(cs) == 4


def test_suggest_buy_and_sell_levels():
    cs = candles()
    s = suggest(cs, rr=2, atr_mult=1, now=26 * DAY)
    prev = cs[-1]                      # h 126, l 122, atr ~4.x
    assert s["trend"] == "UP" and s["recommended"] == "BUY"
    b, se = s["buy"], s["sell"]
    assert b["entry"] == prev["h"] and b["stoploss"] == prev["l"]   # low paas hai (4 < ATR)
    assert b["target"] == pytest.approx(prev["h"] + 2 * 4)
    assert se["entry"] == prev["l"] and se["stoploss"] == prev["h"]
    assert se["target"] == pytest.approx(prev["l"] - 8)


def test_atr_caps_wide_candle_sl():
    cs = candles()
    cs[-1] = {**cs[-1], "h": 140, "l": 110}  # bahut badi range
    s = suggest(cs, now=26 * DAY)
    assert s["buy"]["stoploss"] > 110        # ATR se tight SL
    assert any("range" in n for n in s["notes"])


def test_forming_candle_ignored():
    cs = candles(26)
    assert len(completed(cs, now=25.5 * DAY)) == 25


def test_needs_enough_history():
    with pytest.raises(ValueError):
        suggest(candles(5), now=6 * DAY)


def test_price_round():
    assert price_round(97123.456789, 97000) == 97123.46
    assert price_round(0.0000123456, 0.00001) == 0.00001235


def test_paper_candles_and_suggestion():
    b = PaperBroker({"ETHUSDT": 3000})
    cs = asyncio.run(b.get_candles("ETHUSDT", "1d", 40))
    assert len(cs) == 40 and cs[-1]["c"] == 3000
    s = suggest(cs)
    assert s["buy"]["stoploss"] < s["buy"]["entry"] < s["buy"]["target"]
    assert s["sell"]["target"] < s["sell"]["entry"] < s["sell"]["stoploss"]


def test_parse_candles_formats():
    rows = [[1700000000000, "1", "2", "0.5", "1.5", "10"], {"time": 1699913600, "open": 1, "high": 3, "low": 1, "close": 2}]
    out = parse_candles(rows)
    assert out[0]["t"] == 1699913600 and out[1]["t"] == 1700000000 and out[1]["h"] == 2.0
