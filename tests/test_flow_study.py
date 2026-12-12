import unittest
from unittest.mock import patch

from scripts.flow_archive import interest_history,STEP,timestamp
from scripts.flow_signals import detect,observed_oi,paid_rate
from scripts.flow_study import metrics
from scripts.trend_events import PER_DAY


class FlowStudyTests(unittest.TestCase):
    def test_oi_strict_timing(self):
        t=100*STEP
        oi={t:10000,t-3*STEP:101,t-15*STEP:100,t-27*STEP:104}
        self.assertAlmostEqual(observed_oi(oi,t,15),.01)
        self.assertAlmostEqual(observed_oi(oi,t,75),100/104-1)
        self.assertIsNone(observed_oi(oi,t,20))
        with self.assertRaises(ValueError):
            observed_oi(oi,t,0)

    def test_disagreeing_boundary_snapshots_are_excluded(self):
        rows=iter([["create_time","symbol","sum_open_interest"],
                   ["2026-01-01 00:00:00","A","12"],
                   ["2026-01-01 00:00:00","A","10"],
                   ["2026-01-01 00:05:00","A","5"],
                   ["2026-01-01 00:10:00","A","nan"]])
        with patch("scripts.flow_archive.days",return_value=["day"]),patch("scripts.flow_archive.rows",return_value=rows):
            self.assertEqual(interest_history("A"),{timestamp("2026-01")+STEP:5})

    def test_funding_excludes_new_and_future_settlements(self):
        step=8*60*60*1000
        rates={step*i:.0001 for i in range(40)}
        rates[40*step]=-.0002
        rates[41*step]=.001
        self.assertEqual(paid_rate(rates,sorted(rates),40*step),0)
        self.assertEqual(paid_rate(rates,sorted(rates),40*step+STEP),-1)
        self.assertEqual(paid_rate(rates,sorted(rates),44*step),0)

    def test_signal_uses_only_completed_inputs(self):
        t=timestamp("2025-01")
        length=62*PER_DAY
        start=61*PER_DAY
        end=start+3
        raw=[(t+i*STEP,100,100,100,100,1,.5,100,100,100,100) for i in range(length)]
        spot={row[0]:(100,1,.5) for row in raw}
        for i in range(start,end):
            raw[i]=(t+i*STEP,100,102,100,102,5,4,100,102,100,102)
            spot[t+i*STEP]=(101,5,4)
        oi={t+start*STEP:105,t+(start-12)*STEP:100}
        def build():
            result,_=detect("SOLUSDT",(raw,{},set()),raw,spot,oi)
            return {k:[s for s in v if s[0]<=end] for k,v in result.items() if any(s[0]<=end for s in v)}
        original=build()
        self.assertIn((end,"SOLUSDT",1),original["confirm","all"])
        self.assertEqual(original["expand","oi15"],original["trend","oi15"])
        self.assertEqual(original["crowded","oi15"],original["reverse","oi15"])
        self.assertNotIn(("expand","oi75"),original)
        raw[end]=(t+end*STEP,101,250,1,1,200,1,100,250,1,1)
        spot[t+end*STEP]=(200,10,10)
        oi[t+end*STEP]=1
        self.assertEqual(original,build())
        del spot[t+(end-1)*STEP]
        self.assertNotIn(("confirm","all"),build())

    def test_screen_requires_both_capitals_and_stressed_costs(self):
        rows=[dict(case=case,capital=capital,balance=capital*4,retained=2,rounds=2,
                   active_months=9,trades=20,dd=32,liquidations=0,gaps=0,worst_day=-10)
              for case in ("base","cost") for capital in (10,20) for _ in range(2)]
        self.assertTrue(metrics(rows)["qualified"])
        rows[-1]["balance"]=9
        self.assertFalse(metrics(rows)["qualified"])
        with self.assertRaises(ValueError):
            metrics(rows[:-1])

    def test_relative_uses_previous_volume_and_completed_trend(self):
        from scripts.flow_history import relative
        start=timestamp('2025-01')
        length=62*PER_DAY
        end=61*PER_DAY+12
        btc=[(start+i*STEP,100,100,100,100,1,.5,100,100,100,100) for i in range(length)]
        raw=btc.copy()
        for i in range(end-3,end):
            raw[i]=(start+i*STEP,100,103,100,102.7,5,4,100,103,100,102.7)
        found=relative("SOLUSDT",raw,btc)
        for cut in (.02,.025):
            self.assertEqual(found[cut,"all"],[(end,"SOLUSDT",-1)])
            self.assertEqual(found[cut,"aligned"],[])
            self.assertEqual(found[cut,"counter"],[])
        self.assertEqual(found[.03,"all"],[])

    def test_timing_buckets_are_nested_at_same_event(self):
        from scripts.flow_timing import buckets
        step=60*STEP
        event=(0,"ETHUSDT",1)
        oi={step-15*STEP:98.9,step-27*STEP:100}
        with patch("scripts.flow_timing.detect",return_value=(
                {("squeeze",f"oi{x}"):[event] if x==75 else [] for x in range(15,106,15)},{})):
            hits=buckets("ETHUSDT",([(step,)],{},set()),[],oi,{})
        self.assertEqual(hits[75,.0075],hits[75,.01])
        self.assertEqual(hits[75,.01],[event])
        self.assertFalse(hits[75,.0125])

    def test_monthly_report_rejects_mismatched_cash(self):
        from scripts.flow_report import reconcile, DATES
        row=dict(group="original",pick="defense",capital="10",trades="1",balance="11")
        months=[dict(month=m,cash="11") for m in DATES[-12:]]
        trade=dict(opened=timestamp(months[0]["month"]),closed=timestamp(months[0]["month"])+STEP-1,
                   before="10",net="1",after="11")
        reconcile(row,months,[trade])
        months[2]["cash"]="12"
        with self.assertRaises(ValueError):
            reconcile(row,months,[trade])
