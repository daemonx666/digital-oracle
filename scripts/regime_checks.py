"""Paired robustness diagnostics. These do not feed back into routing or selection."""
import gc
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.regime_study import (
    GROUPS, PRIMARY, DIR, FUNDS, BUDGETS, STEP, Replay, load, reference_days,
    routes, timestamp, write_csv, attribution,
)
from scripts.trend_archive import MONTHS


def diagnose(group):
    first,symbols,limits=GROUPS[group]
    data={s:load(s,first,"2026-11") for s in symbols}
    btc=data["BTCUSDT"][0] if group=="original" else load("BTCUSDT",first,"2026-11")[0]
    engine=Replay(data,reference_days(btc),limits,timestamp(first))
    streams=routes(engine,btc)[0]
    def day(m):
        return (timestamp(m)-engine.origin)//STEP
    start,end=day("2025-01"),len(btc)
    calendar=MONTHS+["2026-12"]
    tables={"diagnostic":[], "rolling":[], "sizing":[], "diagnostic_fills":[]}
    for method in ("static","halt","short",PRIMARY,"long"):
        events=streams[method]
        for policy in BUDGETS:
            cfg=("state",method,12,"C",policy)
            for n in FUNDS:
                def simulate(signals=events,begin=start,finish=end,capital=n,**options):
                    return engine.run(signals,capital,cfg,begin,finish,dated=True,**options)
                row,_,log=simulate(record=True)
                meta=dict(group=group,method=method,policy=policy,capital=n)
                tables["diagnostic_fills"].extend(dict(**meta,**t) for t in log)
                wins=sorted([t for t in log if t["net"]>0],key=lambda t:-t["net"])
                def omit(k):
                    exclude={(t["opened"],t["symbol"]) for t in wins[:k]}
                    reduced=[(i,s,d) for i,s,d in events if (engine.origin+i*STEP,s) not in exclude]
                    return simulate(reduced)[0]["balance"]
                early=simulate(finish=day("2026-11"))[0]
                month=simulate(begin=day("2026-11"))[0]
                sweep=simulate(harvest=True)[0]
                tables["diagnostic"].append(dict(**meta,base=row["balance"],trades=len(log),
                    peak=row["peak"],active=row["active_months"],exclude_one=omit(1),exclude_three=omit(3),
                    pre_nov=early["balance"],last_only=month["balance"],
                    last_share=sum(t["opened"]>=timestamp("2026-11") for t in log),
                    cycles=sweep["cycles"],reserve=sweep["reserve"],wallet=sweep["wallet"],
                    combined=sweep["balance"],turnover=sum(t["entry"]*t["qty"] for t in log),
                    **attribution(log)))
                for m,stop in zip(calendar,calendar[12:]):
                    if m<"2025-01":
                        continue
                    res=simulate(begin=day(m),finish=day(stop))[0]
                    tables["rolling"].append(dict(**meta,start=m,end_exclusive=stop,
                        balance=res["balance"],dd=res["dd"],trades=res["trades"],
                        active=res["active_months"],retained=res["retained"]))
            for n in range(9,22):
                res=simulate(capital=n)[0]
                tables["sizing"].append(dict(group=group,method=method,policy=policy,capital=n,
                    balance=res["balance"],dd=res["dd"],trades=res["trades"],retained=res["retained"]))
    for table,rows in tables.items():
        write_csv(DIR/f"{group}_{table}.csv",rows)
    engine.trade.cache_clear()
    print(group,{k:len(v) for k,v in tables.items()},flush=True)


if __name__=="__main__":
    for group in GROUPS:
        diagnose(group)
        gc.collect()
