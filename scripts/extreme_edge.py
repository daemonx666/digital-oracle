"""Post-selection direction check: independent fixed-horizon observations, not trades."""
from __future__ import annotations

import random
from statistics import median
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.extreme_events import LABELS, detect
from scripts.extreme_study import DIR, PERIOD, SYMBOLS, OTHER, load_history, timestamp, STEP, write_csv

WEEK=7*24*12


def measure(raw,rates,index,side,bars):
    """Return gross, net, higher-cost result in bps per initial unit of notional."""
    start=raw[index][1]
    close=raw[index+bars-1][4]
    adjustment=sum(-side*rates[raw[j][0]]*raw[j][7]
                   for j in range(index+1,index+bars) if raw[j][0] in rates)
    def net(slip):
        entry=start*(1+side*slip)
        exit_price=close*(1-side*slip)
        return 10000*(side*(exit_price-entry)+adjustment-.0005*(entry+exit_price))/start
    return 10000*side*(close-start)/start,net(.0002),net(.0007)


def interval(weeks):
    """Resample calendar weeks jointly for all assets; exploratory, not adjusted for search."""
    rng=random.Random(20261212)
    pairs=[(sum(x),len(x)) for x in weeks]
    estimates=[]
    for _ in range(2000):
        samples=rng.choices(pairs,k=len(pairs))
        size=sum(n for _,n in samples)
        if size:
            estimates.append(sum(total for total,_ in samples)/size)
    estimates.sort()
    return estimates[int(len(estimates)*.025)],estimates[int(len(estimates)*.975)]


def study():
    rows=[]
    for group,symbols in (("original",SYMBOLS),("other",OTHER)):
        data={s:load_history(s,PERIOD) for s in symbols}
        signals=detect(data)
        start=(timestamp(PERIOD[1])-timestamp(PERIOD[0]))//STEP
        end=len(data[symbols[0]][0])
        for name,events in signals.items():
            for hours in (1,4,12):
                bars=12*hours
                cases=[]
                weeks=[[] for _ in range(start,end,WEEK)]
                for i,sym,side in events:
                    if i<start or i+bars>end:
                        continue
                    result=measure(*data[sym],i,side,bars)
                    cases.append(result)
                    weeks[(i-start)//WEEK].append(result[1])
                if not cases:
                    continue
                gross,net,cost=zip(*cases)
                n=len(net)
                lo,hi=interval(weeks)
                rows.append(dict(window=group,rule=name,name=LABELS[name],hours=hours,n=n,
                                 gross_bp=sum(gross)/n,net_bp=sum(net)/n,median_bp=median(net),
                                 high_cost_bp=sum(cost)/n,positive_pct=100*sum(x>0 for x in net)/n,
                                 ex_top5_bp=sum(sorted(net)[:-5])/(n-5) if n>5 else None,
                                 week_lo=lo,week_hi=hi))
    write_csv(DIR/"edges.csv",rows)


if __name__=="__main__":
    study()
