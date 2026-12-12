import unittest
from collections import defaultdict
from math import sin

from scripts.perp_archive import timestamp
from scripts.perp_signals import generate, refine
from scripts.perp_study import STEP, execute, qualifies, select, summarize, weekly_resample


def sample(i, o=100, h=100.1, l=99.9, c=100):
    return (timestamp("2025-01")+i*STEP, o, h, l, c, 10, 6, o, h, l, c)


class StudyTests(unittest.TestCase):
    def test_next_bar_and_stop_priority(self):
        raw = [sample(0), sample(1, 100, 105, 97)]
        changes, adverse = defaultdict(float), defaultdict(float)
        trades = execute("BTCUSDT",raw,{},[(1,1)],0,"A",changes,adverse)
        self.assertEqual(len(trades),1)
        t=trades[0]
        self.assertEqual(t["opened"],raw[1][0])
        self.assertEqual(t["reason"],"stop")
        self.assertAlmostEqual(t["entry"],100.02)
        self.assertLess(t["net"],-11)
        self.assertLess(t["stress"],t["net"])
        self.assertLess(adverse[1],changes[1])

    def test_funding_only_for_existing_positions(self):
        raw=[sample(i) for i in range(3)]
        changes,adverse=defaultdict(float),defaultdict(float)
        trades=[]
        for side,symbol in [(1,"ETHUSDT"),(-1,"BTCUSDT")]:
            trades.extend(execute(symbol,raw,{raw[0][0]:.1,raw[2][0]:.001},[(0,side)],0,"A",changes,adverse))
        self.assertAlmostEqual(trades[0]["funding"],-100/100.02)
        self.assertAlmostEqual(trades[1]["funding"],100/99.98)
        summary,monthly,daily=summarize(trades,changes,adverse,raw[0][0],["2025-01"])
        self.assertAlmostEqual(summary["net"],sum(daily))
        self.assertAlmostEqual(summary["net"],sum(monthly))
        self.assertGreaterEqual(summary["adverse_dd"],summary["dd"])

    def test_pause_ends_on_next_day(self):
        raw=[sample(i,100,101,98) for i in range(290)]
        trades=execute("BTCUSDT",raw,{},[(i,1) for i in range(290)],0,"A",defaultdict(float),defaultdict(float))
        self.assertEqual([t["opened"] for t in trades],[raw[j][0] for j in (0,1,2,288,289)])

    def test_signals_cannot_see_later_bars(self):
        data=[sample(i,100,103,97,100+2*sin(i/14)) for i in range(12*220)]
        def build(raw):
            signals={"BTCUSDT":generate(raw,12,{})}
            refine({"BTCUSDT":(raw,{})},signals)
            return signals["BTCUSDT"]
        cutoff=12*180
        short=build(data[:cutoff])
        full=build(data)
        for name,signals in short.items():
            self.assertEqual(signals,[s for s in full[name] if s[0]<=cutoff])

    def test_selection_respects_stress_and_trade_count(self):
        row=dict(net=20,adverse_dd=2,trades=70,stress=1,positive_coins=2,positive_months=5)
        for change in [dict(trades=59),dict(positive_coins=1),dict(adverse_dd=5.01),dict(stress=-1)]:
            self.assertFalse(qualifies(row,{**row,**change}))
        candidates={("trend","1h","A"):row,("trend","1h","B"):row}
        self.assertEqual(len(select(candidates,candidates)[0]),1)
        self.assertEqual(weekly_resample([1]*30),(30,30))
