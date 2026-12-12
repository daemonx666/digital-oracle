import unittest

from scripts.perp_protection import POLICIES, fill, month, order
from scripts.perp_protection_study import passes
from scripts.small_study import run
from tests.test_perp_study import sample


class ProtectionTests(unittest.TestCase):
    def test_original_replay_matches_without_protections(self):
        events = [(0,"SOLUSDT",1),(1,"SOLUSDT",-1),(2,"SOLUSDT",1)]
        raw = [sample(0,100,105,99),sample(1,100,103,99),sample(2)]
        data = {"SOLUSDT":(raw,{})}
        ref = run(data,events,0,3,20,"R3","B",target=2)
        new = month(data,events,0,3,20,"B",POLICIES["legacy"])
        self.assertAlmostEqual(new["low"]/20,ref["low"])  # Previous ledger reports a capital multiple.
        for k in ("trades","cash","fees","liquidations"):
            self.assertAlmostEqual(new[k],ref[k])

    def test_partial_exit_and_breakeven_next_bar_only(self):
        raw = [sample(0,100,102,99,101),sample(1,101,102,99,100)]
        result=fill(raw,{},0,2,1,2,"SOLUSDT","B",True,0)
        self.assertTrue(result["scaled"])
        self.assertEqual(result["exit_index"],1)
        self.assertEqual(result["reason"],"stop")
        self.assertAlmostEqual(result["net"],1.6-(200+101.6+100)*.0005)

    def test_funding_reduces_after_partial_exit(self):
        raw = [sample(0,100,102,99,101),sample(1,101,102,100.5,101)]
        result=fill(raw,{raw[1][0]:.001},0,2,1,2,"SOLUSDT","B",True,0)
        self.assertAlmostEqual(result["funding"],-.101)
        self.assertAlmostEqual(result["net"],2.6-.101-(200+101.6+101)*.0005)

    def test_short_ambiguous_bar_is_a_loss(self):
        raw=[sample(0,100,102,95)]
        trade=fill(raw,{},0,1,-1,1,"SOLUSDT","B",True,0)
        self.assertEqual(trade["reason"],"stop")
        self.assertFalse(trade["scaled"])
        self.assertLess(trade["net"],0)

    def test_margin_and_size_limits(self):
        self.assertEqual(order(10,10,10,2,POLICIES["reduce"],2,0),45)
        self.assertEqual(order(7,10,10,1,POLICIES["guard"],2,0),0)
        self.assertEqual(order(12,10,15,0,POLICIES["guard"],2,0),0)
        trade=fill([sample(0,100,110,90)],{},0,1,-1,1,"SOLUSDT","B",True,0)
        self.assertEqual(trade["reason"],"liquidation")
        self.assertAlmostEqual(trade["net"],-5.05)

    def test_cooldown_blocks_third_order(self):
        data={"SOLUSDT":([sample(i,100,101,98) for i in range(3)],{})}
        result=month(data,[(i,"SOLUSDT",1) for i in range(3)],0,3,10,"B",POLICIES["cool"])
        self.assertEqual(result["trades"],2)

    def test_absolute_takeout_before_monthly_target(self):
        data={"SOLUSDT":([sample(0,100,105,99),sample(1,100,101,98)],{})}
        result=month(data,[(0,"SOLUSDT",1),(1,"SOLUSDT",1)],0,2,15,"B",
                     POLICIES["legacy"],cashout_at=20)
        self.assertEqual(result["reason"],"cashout")
        self.assertEqual(result["trades"],1)
        self.assertTrue(20<=result["cash"]<30)

    def test_reject_inactive_and_ruined_accounts(self):
        row=dict(active=10,n=10,x2=3,half=0,middle=10,capital=10,carry=11,carry_dd=30)
        self.assertTrue(passes(row))
        for change in (dict(active=6),dict(carry=.5),dict(carry_dd=90),dict(x2=0)):
            self.assertFalse(passes({**row,**change}))
