"""No network or real accounts. Prices, funding and the clock are controlled."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from digital_oracle.futures_engine import (
    backtest, close_position, funding, indicators, liquidation, open_position, settings, trigger,
)
from digital_oracle.futures_market import Market, check, fresh, millis, parse_bars
from digital_oracle.http import HttpClientError
from digital_oracle.monitor_store import Store
from digital_oracle.paper import Paper

BTC = "BTCUSDT"


def candles(n=60):
    return [dict(t=i*60_000, o=100, h=101, l=99, c=100, v=10, buy=7) for i in range(n)]


def price(value=100):
    return dict(t=millis(), mark=value, next=millis()+3_600_000, bids=[[value, 20]], asks=[[value, 20]])


class MarketTests(unittest.TestCase):
    def test_inputs(self):
        for symbol, period in [("XRPUSDT", "5m"), (BTC, "1d"), ("BTC", "1m")]:
            with self.assertRaises(ValueError):
                check(symbol, period)
        for key, val in [("margin", -1), ("leverage", 1.1), ("stop", float("nan")), ("take", True)]:
            with self.assertRaises(ValueError):
                settings({key: val})
        with self.assertRaises(ValueError):
            fresh(millis()-20000)

    def test_bars(self):
        bar = [0, "100", "101", "99", "100", "10", 59999, 0, 0, "7"]
        self.assertEqual(parse_bars([bar], "1m"), candles(1))
        for rows in [[bar, bar], [bar, [120000, *bar[1:6], 179999, *bar[7:]]],
                     [[0, "102", *bar[2:]]]]:
            with self.assertRaises(ValueError):
                parse_bars(rows, "1m")

    def test_quote(self):
        client = Mock()
        stamp = millis()
        def get(url, params):
            self.assertTrue(url.startswith("https://fapi.binance.com/fapi/v1/"))
            if url.endswith("depth"):
                return dict(E=stamp, bids=[["99","2"]], asks=[["100","1"]])
            return dict(time=stamp, symbol=BTC, markPrice="99.5", indexPrice="99.6",
                        lastFundingRate="-0.0001", nextFundingTime=stamp+1000)
        client.get_json.side_effect = get
        quote = Market(client).quote(BTC)
        self.assertEqual(quote["rate"], -0.0001)
        self.assertEqual(quote["asks"], [[100,1]])

    def test_transport_diagnostics_and_cooldown(self):
        client = Mock()
        client.get_json.side_effect = HttpClientError("private", status=429)
        market = Market(client)
        with self.assertRaisesRegex(ValueError, "BTCUSDT depth · HTTP 429"):
            market.get("/fapi/v1/depth", BTC)
        with self.assertRaisesRegex(ValueError, "限流"):
            market.get("/fapi/v1/depth", BTC)
        client.get_json.assert_called_once()

    def test_missing_funding_stops_replay(self):
        client = Mock()
        client.get_json.return_value = []
        with self.assertRaises(ValueError):
            Market(client).funding(BTC, 0, 10*3600_000)


class EngineTests(unittest.TestCase):
    def test_signals_do_not_see_future(self):
        data = candles()
        data[40].update(c=105, h=105)
        signal = indicators(data[:41])[-1]
        self.assertEqual(signal, indicators(data)[40])
        self.assertEqual(signal["signals"], dict(trend=1, breakout=1, revert=-1))
        self.assertEqual(signal["flow"], 4)

    def test_signed_funding_and_costs(self):
        for side in (1,-1):
            pos = open_position(BTC, side, 100, 0, settings({"slip":0}))
            funding(pos, 0.001, 100)
            trade = close_position(pos, 101, 60_000, "test")
            self.assertAlmostEqual(trade["fees"], 0.201)
            self.assertAlmostEqual(trade["net"], 1.8*side - 0.201)
            self.assertEqual(trigger(pos, 96, 105, 96, 105, 500), "止损")

    def test_margin_limits(self):
        for side in (1,-1):
            p = open_position(BTC, side, 100, 0, settings({"slip":0, "leverage":10}))
            level = liquidation(p)
            self.assertAlmostEqual(100 + side*(level-100)*p["qty"], level*p["qty"]*.005)
            self.assertEqual(trigger(p, 1, 300, 1, 300, 0), "模拟强平")
            self.assertAlmostEqual(close_position(p, 1 if side==1 else 300, 1, "gap")["net"], -100.5)

    def test_next_open_funding_and_exit_priority(self):
        data = candles()
        data[39].update(c=105, h=106)
        data[40].update(o=110,h=111,l=109,c=110)
        data[41].update(o=110,h=120,l=100,c=110)
        cfg = settings(dict(slip=0, fee=0, stop=2, take=3))
        result = backtest(BTC, "1m", "breakout", cfg, data, data[40:],
                          [(40*60_000+1,.002,110),(41*60_000,.001,110)])
        first = result["trades"][0]
        self.assertEqual(first["entry"], 110)
        self.assertEqual(first["reason"], "止损")
        self.assertAlmostEqual(first["funding"], -.2)
        self.assertAlmostEqual(first["net"], -4.2)
        self.assertEqual(len(result["curve"]),21)

    def test_no_signal_no_trade(self):
        result = backtest(BTC,"1m","trend",settings({}),candles(),candles()[40:],[])
        self.assertEqual(result["stats"]["profit"],0)
        self.assertIsNone(result["stats"]["win"])


class LedgerTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = Store(Path(root.name)/"db")
        self.market = Mock()
        self.market.quote.side_effect = lambda symbol: price()
        self.ai = SimpleNamespace(model="", enabled=False)
        self.paper = Paper(self.store,self.ai,self.market)
        self.data = dict(symbol=BTC, side=1, slip=0, fee=5)

    def test_persistence_and_single_fill(self):
        self.paper.change("open",self.data)
        with self.assertRaises(ValueError):
            self.paper.change("open",self.data)
        self.paper = Paper(self.store,self.ai,self.market)
        self.assertAlmostEqual(self.paper.state()["available"],9899.9)
        self.market.quote.side_effect=lambda s:price(103)
        self.paper.update(BTC)
        a = self.paper.state()
        self.assertEqual(a["trades"][0]["reason"],"止盈")
        self.assertAlmostEqual(a["cash"],10005.797)
        self.assertAlmostEqual(a["realized"],a["cash"]-10000)
        with self.assertRaises(ValueError):
            self.paper.change("close",self.data)

    def test_partial_failure_does_not_alter_position(self):
        self.paper.change("open",self.data)
        self.market.quote.side_effect = ValueError("offline")
        with self.assertRaises(ValueError):
            self.paper.change("close",self.data)
        self.assertEqual(self.paper.state()["locked"],100)

    def test_consecutive_loss_pause(self):
        for _ in range(3):
            self.paper.change("open",self.data)
            self.paper.change("close",self.data)
        self.assertEqual(self.paper.state()["losses"],3)
        with self.assertRaises(ValueError):
            self.paper.change("open",self.data)
        self.paper.change("resume", self.data)
        self.paper.change("open", self.data)
        self.assertEqual(self.paper.state()["locked"],100)

    def test_auto_signal_once_per_bar(self):
        now = millis()//60_000*60_000+1000
        chart = {"closed":now-61000, "feature":{"signals":{"trend":-1}}}
        self.paper.change("plan", dict(symbol=BTC,interval="1m"))
        with patch("digital_oracle.paper.millis",return_value=now), patch.object(self.paper,"chart",return_value=chart):
            self.paper.update(BTC)
            self.assertEqual(self.paper.state()["locked"],100)
            self.paper.change("close",self.data)
            self.paper.update(BTC)
            self.assertEqual(self.paper.state()["locked"],0)
        self.paper.change("pause",self.data)
        self.assertEqual(self.paper.state()["trades"][0]["side"],-1)

    def test_settlement_once(self):
        self.paper.change("open",self.data)
        when=self.paper.state()["symbols"][0]["position"]["next"]
        self.market.funding.return_value=[(when,.001,100)]
        self.market.quote.side_effect=lambda s:dict(price(),next=when+3600_000)
        with patch("digital_oracle.paper.millis",return_value=when+200):
            self.paper.update(BTC)
            self.paper.change("close",self.data)
        self.assertAlmostEqual(self.paper.state()["trades"][0]["funding"],-.2)
        self.market.funding.assert_called_once()

    def test_cached_tail_is_not_a_confirmed_close(self):
        self.market.bars.return_value = candles(60)
        with patch("digital_oracle.paper.millis",return_value=60*60_000+10):
            with self.assertRaisesRegex(ValueError, "新周期"):
                self.paper.chart(BTC,"1m")
            self.market.bars.return_value = candles(61)
            self.assertEqual(self.paper.chart(BTC,"1m")["closed"],59*60_000)

    def test_no_ai_no_network(self):
        with self.assertRaises(ValueError):
            self.paper.change("report",self.data)
        self.market.quote.assert_not_called()
