"""Chronological intraday trend study with a shared, non-replenished wallet."""
from __future__ import annotations

import argparse
import gc
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.extreme_archive import OTHER
from scripts.extreme_study import ALTERNATE
from scripts.perp_study import OUT, write_csv
from scripts.small_study import LIMITS
from scripts.trend_archive import MONTHS, STEP, SYMBOLS, load, timestamp
from scripts.trend_events import ENTRIES, FILTERS, PER_DAY, daily_state, detect
from scripts.trend_replay import BUDGETS, Replay, reference_days

DIR=OUT/"trend"
FUNDS=(10,20)
CONFIGS=tuple(product(FILTERS,ENTRIES,(3,12),("B","C"),BUDGETS))
TRAIN=(("build","2020-03","2023-01"),("check","2023-01","2025-01"))
TEST=(("primary","2025-01","2026-12"),("full","2020-03","2026-12"))
CROSS=(("transfer","2021-01","2025-01"),("cross_recent","2025-01","2026-12"),
       ("cross_full","2021-01","2026-12"))


def market(first,last,other=False):
    data={s:load(s,first,last) for s in (OTHER if other else SYMBOLS)}
    ref=load("BTCUSDT",first,last)[0] if other else data["BTCUSDT"][0]
    labels=reference_days(ref)
    states=daily_state(ref)
    del ref
    coverage={s:dict(bars=len(raw),unlisted=sum(r is None for r in raw)-sum(raw[i] is None for i in holes),
                     missing=len(holes),rates=len(rates)) for s,(raw,rates,holes) in data.items()}
    print("Data",first,last,coverage,flush=True)
    return (Replay(data,labels,ALTERNATE if other else LIMITS,timestamp(first)),
            detect(data,states),coverage)


def periods(engine,bounds):
    for label,first,last in bounds:
        yield label,(timestamp(first)-engine.origin)//STEP,(timestamp(last)-engine.origin)//STEP


def criteria(rows):
    base=[r for r in rows if r["case"]=="base"]
    cost=[r for r in rows if r["case"]=="cost"]
    assert len(base)==len(cost)==4
    active=min(r["active_months"]/r["n_months"] for r in base)
    exposed=min(min(r["up_days"],r["down_days"]) for r in base)
    worst=min(r["balance"]/r["capital"] for r in base)
    stressed=min(r["balance"]/r["capital"] for r in cost)
    dd=max(r["dd"] for r in base)
    day=min(r["worst_day"] for r in base)
    rounds=min(r["retained"] for r in base)
    peak=min(r["rounds"] for r in base)
    total=sum(r["rounds"] for r in base)
    valid=active>=.5 and exposed>=3
    good=valid and rounds>=2 and dd<=50 and day>=-20 and stressed>=1 and not any(
        r["liquidations"] or r["gaps"] for r in rows)
    return dict(qualified=good,coverage=valid,min_active=active,min_extreme=exposed,worst=worst,
                stress=stressed,dd=dd,day=day,retained=rounds,peak_rounds=peak,total_rounds=total)


def choose(results):
    ranked=[]
    for cfg,rows in results.items():
        summary=criteria(rows)
        ranked.append(dict(config=cfg,**summary))
    def eligible(r):
        return (r["qualified"],r["coverage"])
    best=max(ranked,key=lambda r:(*eligible(r),min(r["stress"],r["worst"]),-r["dd"]))
    upside=max(ranked,key=lambda r:(*eligible(r),r["peak_rounds"],r["total_rounds"],r["worst"],-r["dd"]))
    defensive=max(ranked,key=lambda r:(*eligible(r),-r["dd"],r["day"],r["worst"]))
    picks={"robust":best,"rounds":upside}
    if defensive not in picks.values():
        picks["defensive"]=defensive
    print("Qualified",sum(r["qualified"] for r in ranked),"coverage",sum(r["coverage"] for r in ranked),flush=True)
    for name,r in picks.items():
        print(name,r["config"],r["worst"],r["stress"],r["dd"],flush=True)
    write_csv(DIR/"ranking.csv",[{**r,"config":"_".join(map(str,r["config"]))} for r in ranked])
    (DIR/"locked.json").write_text(json.dumps(picks,indent=2)+"\n")


def control_picks():
    # Exploratory comparisons bypass activity gates. Fixed before running audit.
    import csv
    with (DIR/"ranking.csv").open() as f:
        rows=list(csv.DictReader(f))
    out={}
    for label,metric in (("peak","total_rounds"),("floor","worst")):
        row=max(rows,key=lambda r:float(r[metric]))
        trend,entry,size,profile,policy=row["config"].split("_")
        out[label]=dict(config=[trend,entry,int(size),profile,policy],metric=metric,
                        reason="diagnostic only; no coverage gate")
    return out


def select():
    engine,events,_=market("2020-01","2024-12")
    results={}
    for j,cfg in enumerate(CONFIGS,1):
        rows=[]
        for window,begin,end in periods(engine,TRAIN):
            for amount,case in product(FUNDS,("base","cost")):
                row,_,_=engine.run(events.get(cfg[:3],[]),amount,cfg,begin,end,case=case)
                rows.append(dict(window=window,n_months=34 if window=="build" else 24,**row))
        results[cfg]=rows
        if j%150==0:
            print(j,engine.trade.cache_info(),flush=True)
    write_csv(DIR/"select.csv",[r for rows in results.values() for r in rows])
    choose(results)
    (DIR/"controls.json").write_text(json.dumps(control_picks(),indent=2)+"\n")


def regimes(days):
    groups={"rally":lambda d:d["btc"]>=5,"selloff":lambda d:d["btc"]<=-5,
            "ordinary":lambda d:abs(d["btc"])<5,
            "up30":lambda d:d["btc30"]>=20,"down30":lambda d:d["btc30"]<=-20,
            "range30":lambda d:abs(d["btc30"])<=5}
    for regime,fn in groups.items():
        sub=[d for d in days if fn(d)]
        active=[d for d in sub if d["active"]]
        if not sub:
            continue
        worst=min(sub,key=lambda d:d["pct"])
        yield dict(regime=regime,n=len(sub),exposed=len(active),wins=sum(d["pct"]>0 for d in active),
                   net=sum(d["pnl"] for d in active),mean=sum(d["pct"] for d in active)/len(active) if active else None,
                   worst=worst["pct"],worst_date=worst["date"],btc_on_worst=worst["btc"])


def audit():
    choices=json.loads((DIR/"locked.json").read_text())
    choices.update(json.loads((DIR/"controls.json").read_text()))
    summary,stress,ledger,fills,starts,coverage,cycles=[],[],[],[],[],[],[]
    for other,bounds in ((False,TEST),(True,CROSS)):
        first="2020-11" if other else "2020-01"
        engine,events,counts=market(first,"2026-11",other)
        coverage.extend(dict(symbol=s,first=first,**counts[s]) for s in counts)
        for window,begin,end in periods(engine,bounds):
            for name,pick in choices.items():
                cfg=tuple(pick["config"])
                signals=events.get(cfg[:3],[])
                for amount,case in product(FUNDS,("base","cost","delay","stress","minimum20")):
                    keys=dict(window=window,pick=name)
                    swept,_,_=engine.run(signals,amount,cfg,begin,end,case=case,harvest=True)
                    cycles.append(dict(**keys,**swept))
                    row,days,log=engine.run(signals,amount,cfg,begin,end,case=case,record=case=="base")
                    summary.append(dict(**keys,**row))
                    if not days:
                        continue
                    keys["capital"]=amount
                    stress.extend(dict(**keys,**s) for s in regimes(days))
                    # Monthly endpoints for the report; preserve individual extreme days.
                    for i,d in enumerate(days):
                        if i+1==len(days) or days[i+1]["date"][:7]!=d["date"][:7] or d["regime"]!="normal":
                            ledger.append(dict(**keys,month_end=int(i+1==len(days) or days[i+1]["date"][:7]!=d["date"][:7]),**d))
                    fills.extend(dict(**keys,**t) for t in log)
                    if window in ("full","cross_full"):
                        calendar=MONTHS+[ "2026-12" ]
                        for m,stop in zip(calendar,calendar[12:]):
                            i=(timestamp(m)-engine.origin)//STEP
                            k=(timestamp(stop)-engine.origin)//STEP
                            if i>=begin and k<=end:
                                r,_,_=engine.run(signals,amount,cfg,i,k)
                                starts.append(dict(window=window,pick=name,start=m,**r))
            print(window,len(summary),flush=True)
        engine.trade.cache_clear()
        del engine,events
        gc.collect()
    for name,values in (("audit",summary),("regimes",stress),("observations",ledger),
                        ("trades",fills),("rolling",starts),("coverage",coverage),("cycles",cycles)):
        write_csv(DIR/(name+".csv"),values)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=["select","audit"])
    DIR.mkdir(exist_ok=True,parents=True)
    args=parser.parse_args()
    (select if args.stage=="select" else audit)()
