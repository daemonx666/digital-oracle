import unittest
from scripts.trend_archive import timestamp,STEP
from scripts.trend_events import daily_state,PER_DAY
from scripts.trend_replay import Ledger,Replay,unit_trade,reference_days
from scripts.trend_study import criteria,regimes
from tests.test_perp_study import sample


def path(net):
    return (1,net,min(0,net),max(0,net),[(0,net)],"time",0,0)


class TrendReplayTests(unittest.TestCase):
    def test_levels_do_not_repeat_after_a_loss(self):
        book=Ledger(10)
        for i,value in enumerate([11,-7,8,23,-25]):
            book.apply(path(value),1,i)
        self.assertEqual(book.levels,[0,3])
        self.assertEqual(book.realized_peak,45)
        self.assertEqual(book.balance,20)
        self.assertAlmostEqual(book.drawdown,25/45)

    def test_no_current_day_information(self):
        bars=[sample(i,100,102,99,100+i/20000) for i in range(61*PER_DAY)]
        base=daily_state(bars)
        for i in range(60*PER_DAY,61*PER_DAY):
            bars[i]=sample(i,50,60,45,50)
        changed=daily_state(bars)
        self.assertEqual(base[60],changed[60])
        self.assertNotEqual(base[61],changed[61])

    def test_gap_conservatively_consumes_margin(self):
        bars=[sample(i) for i in range(5)]
        bars[2]=None
        result=unit_trade((bars,{}, {2}),1,1,"C",0)
        self.assertEqual(result[5],"gap")
        self.assertAlmostEqual(result[1],-5.05)

    def test_intraday_exit_and_single_settlement(self):
        bars=[sample(i) for i in range(2*PER_DAY)]
        rates={bars[i][0]:.001 for i in (280,281,288)}
        result=unit_trade((bars,rates,set()),280,1,"B",0)
        self.assertEqual(result[0],287)
        self.assertAlmostEqual(result[-1],-.1)

    def test_stop_precedes_take(self):
        result=unit_trade(([sample(0,100,103,95)],{},set()),0,-1,"B",0)
        self.assertEqual(result[5],"stop")
        self.assertLess(result[1],-1.6)

    def test_ledger_and_daily_close_match(self):
        raw=[sample(i) for i in range(3*PER_DAY)]
        raw[300]=sample(300,100,105,99,104)
        rep=Replay({"A":(raw,{},set())},reference_days(raw),{"A":(5,.01)},timestamp("2025-01"))
        cfg=("ma","retest",3,"B","steady")
        trades=[(300,"A",1),(2*PER_DAY+22*12,"A",1)]
        result,days,tx=rep.run(trades,10,cfg,288,864,record=True)
        self.assertEqual(result["trades"],1)
        self.assertAlmostEqual(result["balance"],tx[-1]["after"])
        self.assertAlmostEqual(days[-1]["equity"],result["balance"])
        self.assertGreater(result["balance"],10)
        delayed=rep.run(trades,10,cfg,288,864,case="delay")[0]
        self.assertLess(delayed["balance"],10)

    def test_harvest_reserve_is_not_used_for_later_entries(self):
        raw=[sample(i,100,106,99,102) for i in range(3*PER_DAY)]
        rep=Replay({"A":(raw,{},set())},reference_days(raw),{"A":(1,.001)},timestamp("2025-01"))
        events=[(300+i,"A",1) for i in range(6)]
        cfg=("momentum","burst",12,"C","rapid")
        r,_,tx=rep.run(events,10,cfg,288,864,record=True,harvest=True)
        self.assertEqual(r["cycles"],3)
        self.assertEqual([round(t["qty"],5) for t in tx[::2]],[tx[0]["qty"]]*3)
        self.assertAlmostEqual(r["wallet"],10)
        self.assertAlmostEqual(r["reserve"]+r["wallet"],r["balance"])
        self.assertEqual(len(r["sweep_dates"].split("|")),3)

    def test_regimes_count_idle_days_separately(self):
        rows=[dict(date=str(i),btc=b,btc30=25,active=int(i==1),pct=-2 if i==1 else 0,pnl=-.2 if i==1 else 0)
              for i,b in enumerate((6,7,-8))]
        result={r["regime"]:r for r in regimes(rows)}
        self.assertEqual(result["rally"]["n"],2)
        self.assertEqual(result["rally"]["exposed"],1)
        self.assertEqual(result["selloff"]["exposed"],0)
        self.assertEqual(result["up30"]["worst"],-2)

    def test_coverage_and_retained_rounds_required(self):
        rows=[dict(case=c,capital=10,balance=41,retained=2,rounds=2,dd=40,worst_day=-15,
                   active_months=14,n_months=24,up_days=3,down_days=4,liquidations=0,gaps=0)
              for c in ("base","cost") for _ in range(4)]
        self.assertTrue(criteria(rows)["qualified"])
        rows[0]["down_days"]=0
        self.assertFalse(criteria(rows)["qualified"])
        rows[0].update(down_days=4,retained=1)
        self.assertFalse(criteria(rows)["qualified"])
