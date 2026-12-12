"""Post-hoc test of the strongest fixed-horizon observation, never used for ranking."""
from __future__ import annotations

from statistics import median
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.extreme_edge import measure, interval, WEEK
from scripts.extreme_study import (DIR,TRAIN,AUDIT,SYMBOLS,OTHER,STEP,ALTERNATE,LIMITS,FUNDS,
                                   timestamp,load_history,detect,replay,write_csv)


def check():
    observations,accounts,ledger,fills=[],[],[],[]
    for window,months in {**TRAIN,**AUDIT}.items():
        other=window=="other"
        data={s:load_history(s,months) for s in (OTHER if other else SYMBOLS)}
        events=detect(data)["basis"]
        origin=next(iter(data.values()))[0][0][0]
        start=(timestamp(months[1])-origin)//STEP
        end=len(next(iter(data.values()))[0])
        # Same set of opportunities even when delayed five minutes.
        for delay in (0,1):
            weekly=[[] for _ in range(start,end,WEEK)]
            metrics=[]
            for i,sym,side in events:
                if i<start or i+145>end:
                    continue
                values=measure(*data[sym],i+delay,side,144)
                weekly[(i-start)//WEEK].append(values[1])
                metrics.append(values)
            gross,net,stress=zip(*metrics)
            lo,hi=interval(weekly)
            n=len(net)
            observations.append(dict(window=window,delay_minutes=delay*5,n=n,gross_bp=sum(gross)/n,
                                     net_bp=sum(net)/n,median_bp=median(net),
                                     stress_bp=sum(stress)/n,trim_bp=sum(sorted(net)[:-5])/(n-5),
                                     week_lo=lo,week_hi=hi))
        # Reuse a tested exit profile and risk budget; no re-optimisation by market.
        for capital in FUNDS:
            for case in ("base","delay","cost"):
                stats,rows,tx=replay(data,events,months,("basis","B","guard"),capital,
                                 ALTERNATE if other else LIMITS,case,details=case=="base")
                accounts.append(dict(window=window,**stats))
                ledger.extend(dict(window=window,**r) for r in rows)
                fills.extend(dict(window=window,**t) for t in tx)
        print(window,len(events),flush=True)
    write_csv(DIR/"basis_months.csv",ledger)
    write_csv(DIR/"basis_fills.csv",fills)
    write_csv(DIR/"basis_edge.csv",observations)
    write_csv(DIR/"basis_wallet.csv",accounts)


if __name__=="__main__":
    check()
