import unittest
from copy import deepcopy

from scripts.extreme_events import detect
from scripts.extreme_study import replay, qualify
from scripts.extreme_edge import measure
from tests.test_perp_study import sample


def dataset():
    rows=[sample(i) for i in range(420)]
    for start in (300,330,390):
        for j in range(3):
            row=list(sample(start+j,100+j,101+j,100+j,101+j))
            row[5:7]=[60,49]
            row[-1]=102.8
            rows[start+j]=tuple(row)
    return {"SOLUSDT":(rows,{})}


class ExtremeTests(unittest.TestCase):
    def test_next_open_and_cooldown(self):
        result=detect(dataset())
        self.assertEqual(result["wave"],[(303,"SOLUSDT",1),(393,"SOLUSDT",1)])
        self.assertEqual(result["snap"][0],(303,"SOLUSDT",-1))
        self.assertEqual(result["basis"][0],(303,"SOLUSDT",-1))
        self.assertEqual(result["failed"][0],(306,"SOLUSDT",-1))

    def test_no_future_and_synchronization(self):
        data=dataset()
        data["BTCUSDT"]=deepcopy(data["SOLUSDT"])
        full=detect(data)
        truncated=detect({s:(r[:303],f) for s,(r,f) in data.items()})
        self.assertEqual(len(truncated["sync"]),2)
        self.assertFalse(full["isolated"])
        for k,v in truncated.items():
            self.assertEqual(v,[ev for ev in full[k] if ev[0]<=303])
        data["BTCUSDT"][0].pop()
        with self.assertRaises(ValueError):
            detect(data)

    def test_entry_minimum_and_delay(self):
        months=["2024-12","2025-01"]
        # Build a January vector including the previous month as warmup.
        from scripts.perp_archive import timestamp,after_month
        from scripts.perp_study import STEP
        start=timestamp(months[0])
        first=(timestamp(months[1])-start)//STEP
        data={"TEST":([(t,*sample(0)[1:]) for t in range(start,after_month(months[1]),STEP)],{})}
        data["TEST"][0][first]=sample(0,100,105,100,105)
        args=(data,[(first,"TEST",1)],months,("jump","B","legacy"),10)
        skipped=replay(*args,{"TEST":(500,1)},"base")[0]
        self.assertEqual(skipped["trades"],0)
        now=replay(*args,{"TEST":(5,1)},"base")[0]
        late=replay(*args,{"TEST":(5,1)},"delay")[0]
        self.assertGreater(now["wallet"],10)
        self.assertLess(late["wallet"],10)

    def test_net_includes_costs_and_one_funding_event(self):
        bars=[sample(i) for i in range(3)]
        for side in (1,-1):
            gross,net,stress=measure(bars,{bars[0][0]:.03,bars[1][0]:.001},0,side,3)
            self.assertEqual(gross,0)
            self.assertAlmostEqual(net,-14-10*side)
            self.assertAlmostEqual(stress,-24-10*side)

    def test_incomplete_screen_is_not_eligible(self):
        with self.assertRaises(ValueError):
            qualify([])
