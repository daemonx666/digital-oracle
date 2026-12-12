import unittest

from scripts.small_study import run, summary
from tests.test_perp_study import sample


class SmallAccountTests(unittest.TestCase):
    def test_minimum_value_blocks_btc(self):
        raw=[sample(0)]
        result=run({"BTCUSDT":(raw,{})},[(0,"BTCUSDT",1)],0,1,10,"R1","B")
        self.assertEqual(result["skipped"],1)
        self.assertEqual(result["cash"],10)

    def test_one_wallet_one_position(self):
        raw=[sample(0),sample(1)]
        data={s:(raw,{}) for s in ("ETHUSDT","SOLUSDT")}
        result=run(data,[(0,"ETHUSDT",1),(0,"SOLUSDT",-1)],0,2,20,"R2","C")
        self.assertEqual(result["trades"],1)
        self.assertLess(result["cash"],20)

    def test_liquidation_precedes_stop(self):
        data={"SOLUSDT":([sample(0,100,110,95)],{})}
        result=run(data,[(0,"SOLUSDT",1)],0,1,10,"R4","C")
        self.assertEqual(result["liquidations"],1)
        self.assertLess(result["cash"],3)
        self.assertGreater(result["cash"],2)

    def test_peak_and_month_end_are_different(self):
        data={"SOLUSDT":([sample(0,100,106,100),sample(1,100,100,94)],{})}
        result=run(data,[(0,"SOLUSDT",1),(1,"SOLUSDT",1)],0,2,10,"R4","C")
        counts=summary([result])
        self.assertEqual(counts["ever2"],1)
        self.assertEqual(counts["x2"],0)
        locked=run(data,[(0,"SOLUSDT",1),(1,"SOLUSDT",1)],0,2,10,"R4","C",target=2)
        self.assertEqual(locked["trades"],1)
        self.assertEqual(locked["multiple"],result["best"])
        self.assertGreaterEqual(locked["cash"],20)
