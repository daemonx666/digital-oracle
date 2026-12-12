"""Locked signal screen, cross-market audit and conditional OI event study."""
from __future__ import annotations

import argparse
from collections import defaultdict
import gc
from itertools import product
import json
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.flow_archive import DATES, spot_history, interest_history
from scripts.flow_signals import LABELS, INTEREST, GATES, detect
from scripts.extreme_edge import measure, interval, WEEK
from scripts.regime_study import GROUPS, FUNDS, OUT, Replay, reference_days, load, timestamp, STEP, write_csv
from scripts.trend_study import regimes

DIR=OUT/"flows"
START="2023-12"
MID="2024-12"
CUT="2025-12"
END="2026-12"
CASES=("base","cost","delay","stress","minimum20")
RULES=list(product(LABELS,GATES,("adaptive","rapid")))


def market(group,end,with_oi=False):
    _,symbols,limits=GROUPS[group]
    data={s:load(s,DATES[0],end) for s in symbols}
    btc=data["BTCUSDT"][0] if group=="original" else load("BTCUSDT",DATES[0],end)[0]
    engine=Replay(data,reference_days(btc),limits,timestamp(DATES[0]))
    merged=defaultdict(list)
    coverage=[]
    for s,record in data.items():
        spot=spot_history(s)
        oi=interest_history(s) if with_oi else {}
        events,counters=detect(s,record,btc,spot,oi)
        for key,rows in events.items():
            merged[key].extend(rows)
        coverage.append(dict(group=group,symbol=s,raw_bars=len(record[0]),mark_or_trade_gaps=len(record[2]),
                             spot_rows=len(spot),oi_rows=len(oi),**counters))
        del spot,oi
    print(group,end,"events",sum(map(len,merged.values())),flush=True)
    return engine,{k:sorted(v) for k,v in merged.items()},coverage


def index(engine,month):
    return (timestamp(month)-engine.origin)//STEP


def replay(engine,events,span,cfg,n,case="base",*,harvest=False,record=False,profile="C"):
    rule,gate,risk=cfg
    row,days,tx=engine.run(events.get((rule,gate),[]),n,(gate,rule,3,profile,risk),
                           index(engine,span[0]),index(engine,span[1]),case=case,
                           record=record,harvest=harvest,dated=True)
    return row,days,tx


def metrics(rows):
    base=[r for r in rows if r["case"]=="base"]
    cost=[r for r in rows if r["case"]=="cost"]
    if len(base)!=4 or len(cost)!=4:
        raise ValueError("incomplete paired comparison")
    coverage=min(r["active_months"] for r in base)>=6 and min(r["trades"] for r in base)>=12
    worst=min(r["balance"]/r["capital"] for r in base)
    stress=min(r["balance"]/r["capital"] for r in cost)
    dd=max(r["dd"] for r in base)
    kept=min(r["retained"] for r in base)
    reached=min(r["rounds"] for r in base)
    qualified=(coverage and kept>=2 and stress>=1 and dd<=50
               and min(r["worst_day"] for r in base)>=-20
               and not any(r["liquidations"] or r["gaps"] for r in rows))
    return dict(qualified=qualified,active=coverage,worst=worst,stress=stress,max_dd=dd,kept=kept,
                reached=reached,total=sum(r["rounds"] for r in base))


def screen():
    engine,events,_=market("original","2025-11")
    all_rows,ranking=[],[]
    for cfg in RULES:
        rows=[]
        for span,n,case in product([(START,MID),(MID,CUT)],FUNDS,("base","cost")):
            row,_,_=replay(engine,events,span,cfg,n,case)
            rows.append(dict(first=span[0],**row))
        all_rows.extend(rows)
        ranking.append(dict(rule=cfg[0],gate=cfg[1],risk=cfg[2],**metrics(rows)))
    ranked=sorted(ranking,key=lambda r:(r["qualified"],r["active"],min(r["worst"],r["stress"]),-r["max_dd"]),reverse=True)
    best=ranked[0]
    aggressive=max((r for r in ranking if r!=best),key=lambda r:(
        r["qualified"],r["active"],r["reached"],r["total"],r["worst"],-r["max_dd"]))
    choices={"defense":best,"rounds":aggressive}
    print("eligible",sum(r["active"] for r in ranked),"qualified",sum(r["qualified"] for r in ranked),choices)
    write_csv(DIR/"train.csv",all_rows)
    write_csv(DIR/"ranking.csv",ranked)
    (DIR/"locked.json").write_text(json.dumps(choices,ensure_ascii=False,indent=2)+"\n")


def event_score(engine,events,start,end,hours):
    count=hours*12
    weeks=[[] for _ in range(start,end,WEEK)]
    values=[]
    for i,s,side in events:
        if i<start or i+count>end:
            continue
        raw,rates,holes=engine.data[s]
        if any(j in holes for j in range(i,i+count)):
            continue
        gross,net,cost=measure(raw,rates,i,side,count)
        weeks[(i-start)//WEEK].append(net)
        values.append((gross,net,cost))
    n=len(values)
    gross,net,cost=zip(*values) if n else ([],[],[])
    lo,hi=interval(weeks) if n>=10 else (None,None)
    return dict(hours=hours,n=n,gross_bp=sum(gross)/n if n else None,net_bp=sum(net)/n if n else None,
                cost_bp=sum(cost)/n if n else None,median_bp=median(net) if n else None,
                trimmed_bp=sum(sorted(net)[:-5])/(n-5) if n>5 else None,lo=lo,hi=hi)


def audit_group(group,oi):
    engine,events,coverage=market(group,"2026-11",oi)
    if oi:
        choices={rule+"_"+gate:(rule,gate,"adaptive") for rule,gate in product(INTEREST,("oi15","oi75"))}
        keys=list(product(INTEREST,("oi15","oi75")))
    else:
        locked=json.loads((DIR/"locked.json").read_text())
        choices={key:(v["rule"],v["gate"],v["risk"]) for key,v in locked.items()}
        choices.update(price=("impulse","all","adaptive"),spot=("confirm","all","adaptive"),
                       spread=("basis","all","adaptive"),relative=("pair","all","adaptive"),
                       funding=("funding","all","adaptive"))
        keys=list(dict.fromkeys([(r,"all") for r in LABELS]+[v[:2] for v in choices.values()]))
    results,tx,balances,conditions,edges,starts=[],[],[],[],[],[]
    for rule,gate in keys:
        for h in (1,4,12):
            edges.append(dict(group=group,rule=rule,gate=gate,
                **event_score(engine,events.get((rule,gate),[]),index(engine,CUT),index(engine,END),h)))
    for (pick,cfg),n in product(choices.items(),FUNDS):
        meta=dict(group=group,pick=pick,capital=n)
        for case in CASES:
            r,days,fills=replay(engine,events,(CUT,END),cfg,n,case,record=case=="base")
            save,_,_=replay(engine,events,(CUT,END),cfg,n,case,harvest=True)
            results.append(dict(group=group,pick=pick,**r,sweeps=save["cycles"],withdrawn=save["reserve"],
                                wallet=save["wallet"],wealth=save["balance"]))
            if case!="base":
                continue
            tx.extend(dict(**meta,**t) for t in fills)
            conditions.extend(dict(**meta,**row) for row in regimes(days))
            for i,d in enumerate(days):
                if i==len(days)-1 or days[i+1]["date"][:7]!=d["date"][:7]:
                    balances.append(dict(**meta,month=d["date"][:7],cash=d["equity"]))
        calendar=DATES+[END]
        for a,b in zip(calendar,calendar[6:]):
            if a<CUT:
                continue
            r,_,_=replay(engine,events,(a,b),cfg,n)
            starts.append(dict(**meta,first=a,until=b,cash=r["balance"],dd=r["dd"],trades=r["trades"]))
    prefix="oi" if oi else group
    for name,rows in (("audit",results),("trades",tx),("regimes",conditions),("months",balances),
                      ("edges",edges),("rolling",starts),("coverage",coverage)):
        write_csv(DIR/f"{prefix}_{name}.csv",rows)
    engine.trade.cache_clear()
    print(prefix,len(results),len(tx),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=("screen","audit","oi"))
    stage=parser.parse_args().stage
    DIR.mkdir(exist_ok=True,parents=True)
    if stage=="screen":
        screen()
    elif stage=="oi":
        audit_group("original",True)
    else:
        for group in GROUPS:
            audit_group(group,False)
            gc.collect()
