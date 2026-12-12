import unittest
from types import SimpleNamespace

from scripts.regime_signals import PER_DAY, context, decide, shadow, triggers
from scripts.regime_study import assess, attribution
from tests.test_perp_study import sample


class SwitchTests(unittest.TestCase):
    def test_selection_excludes_unclosed_and_expired_orders(self):
        t=200*PER_DAY
        hist={(1,"burst"):[(0,9999.)]+[(t-i,5.) for i in range(8,0,-1)]+[(t,-10000.),(t+1,-10000.)]}
        self.assertEqual(decide(hist,1,t,180),("burst",8,5.))
        self.assertEqual(decide(hist,1,t+1,180),("flat",0,0.))
        self.assertEqual(decide(hist,0,t,180),("flat",0,0.))

    def test_one_outlier_does_not_qualify(self):
        hist={(0,"band"):[(i,-1.) for i in range(7)]+[(7,20000.)]}
        self.assertEqual(decide(hist,0,100,180)[0],"flat")
        hist[(0,"band")]=[(i,10.) for i in range(7)]
        self.assertEqual(decide(hist,0,100,180)[0],"flat")

    def test_breaker_does_not_see_the_end_of_the_day(self):
        raw=[sample(i) for i in range(62*PER_DAY)]
        start=60*PER_DAY
        before,pause=context(raw)
        self.assertNotIn(start+12,pause)
        raw[start+11]=sample(start+11,100,106,99,104)
        after,pause=context(raw)
        self.assertEqual(before[60],after[60])
        self.assertNotIn(start,pause)
        self.assertIn(start+12,pause)
        self.assertIn(start+20*12,pause)
        self.assertNotIn(start+PER_DAY,pause)
        raw[start+PER_DAY-1]=sample(start+PER_DAY-1,100,101,93,94)
        self.assertIn(start+PER_DAY,context(raw)[1])

    def test_shadow_does_not_stack_signals(self):
        engine=SimpleNamespace(trade=lambda *args:(3,1.),data={"A":([sample(i) for i in range(6)],{},set())})
        obs=shadow(engine,[(1,"A",1),(2,"A",1)])
        self.assertEqual(len(obs),1)
        self.assertEqual(obs[0][0],3)

    def test_future_ohlc_does_not_affect_previous_signal(self):
        raw=[sample(i) for i in range(63*PER_DAY)]
        start=61*PER_DAY
        for j in range(start,start+12):
            b=list(sample(j,100,105,100,105))
            b[5]=120
            b[6]=110
            raw[j]=tuple(b)
        # Earlier daily closes are flat; the following day breaks the channel.
        for j in range(start+PER_DAY,start+PER_DAY+12):
            b=list(sample(j,105,108,105,108))
            b[5]=120
            b[6]=110
            raw[j]=tuple(b)
        offset=start+PER_DAY+12
        raw[start+PER_DAY-1]=sample(start+PER_DAY-1,100,105,100,105)
        before=[s for s in triggers((raw,{},set())) if s[0]<=offset]
        # The previous UTC close already emitted a burst. The 6-hour
        # cooldown suppresses another burst, but not the new level break.
        self.assertIn((offset-12,"burst",1),before)
        self.assertNotIn((offset,"burst",1),before)
        self.assertIn((offset,"level",1),before)
        raw[offset+2]=sample(offset+2,100,200,50,190)
        self.assertEqual(before,[s for s in triggers((raw,{},set())) if s[0]<=offset])

    def test_no_trades_fails_activity(self):
        row=dict(retained=2,dd=20,worst_day=-5,up_days=3,down_days=3,active_months=0,
                 liquidations=0,gaps=0,capital=10,balance=40)
        self.assertFalse(assess(row,row,12))
        row["active_months"]=10
        self.assertTrue(assess(row,row,12))
        self.assertFalse(assess(row,dict(row,balance=9),12))

    def test_fee_attribution_notional_weight(self):
        rows=[dict(entry=100,qty=1,net=1,fees=.1,funding=-.2,reason="take"),
              dict(entry=100,qty=3,net=-3,fees=.3,funding=0,reason="stop")]
        r=attribution(rows)
        self.assertAlmostEqual(r["pre_fee_bp"],20)
        self.assertAlmostEqual(r["net_bp"],0)
        self.assertEqual(r["net"],-2)
        self.assertAlmostEqual(r["pre_fee"]-r["fees"]+r["funding"],r["net"])
