"""Research-only low-frequency study. No exchange account or orders."""
from __future__ import annotations

import argparse
import json
import sys
from itertools import product
from math import log
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.extreme_archive import OTHER, PERIOD
from scripts.extreme_events import LABELS, detect
from scripts.perp_archive import BLIND, EARLY, EXTRA, MONTHS, SYMBOLS, after_month, load_history, timestamp
from scripts.perp_protection import POLICIES, month
from scripts.perp_study import OUT, STEP, write_csv
from scripts.small_study import LIMITS

DIR = OUT / "extreme"
# Different instruments, same dates. These are not independent samples in time.
ALTERNATE = {"BNBUSDT":(5,.01), "DOGEUSDT":(5,1.), "XRPUSDT":(5,1.)}
TRAIN = {"2021":BLIND, "2022H1":EXTRA[:7], "2022-23":EARLY, "2023-25":MONTHS[:25]}
AUDIT = {"original":PERIOD, "other":PERIOD}
CONFIGS = tuple(product(LABELS, ("B","C"), ("legacy","guard","defense")))
FUNDS=(10,20)


def replay(data, events, months, config, capital, limits, case, details=False):
    rule,profile,policy=config
    if case=="delay":
        events=[(i+1,s,d) for i,s,d in events]
    if case=="minimum20":
        limits={s:(max(20,v),step) for s,(v,step) in limits.items()}
    options=dict(profile=profile,policy=POLICIES[policy],limits=limits,
                 slip=.0007 if case=="cost" else .0002)
    keys=dict(rule=rule,profile=profile,policy=policy,capital=capital,case=case)
    origin=next(iter(data.values()))[0][0][0]
    balance=peak=capital
    reserve=0
    dd=0.
    rows,tx=[],[]
    for m in months[1:]:
        start=(timestamp(m)-origin)//STEP
        end=(after_month(m)-origin)//STEP
        reset=month(data,events,start,end,capital,**options)
        logbook=[] if details else None
        takeout=2*capital if case=="withdraw" and not reserve else None
        held=month(data,events,start,end,balance,log=logbook,cashout_at=takeout,**options)
        if logbook:
            tx.extend(dict(**keys,month=m,**fill) for fill in logbook)
        # In the withdrawal experiment the drawdown is for the trading wallet.
        # Avoid mixing it with total-wealth drawdowns: report it only in other cases.
        dd=max(dd,100*(1-held["low"]/peak),held["drawdown"])
        peak=max(peak,held["peak"])
        balance=held["cash"]
        if held["reason"]=="cashout":
            balance-=capital
            reserve=capital
        rows.append(dict(**keys,month=m,reset=reset["cash"],reset_count=reset["trades"],
                         balance=balance,reserve=reserve,wealth=balance+reserve,
                         low=held["low"],fees=held["fees"],skipped=held["skipped"],
                         count=held["trades"],liqs=held["liquidations"],reason=held["reason"]))
    results=[r["reset"] for r in rows]
    stats=dict(**keys,n=len(rows),active=sum(r["reset_count"]>0 for r in rows),
               reset2=sum(x>=2*capital for x in results),half=sum(x<=.5*capital for x in results),
               reset_median=median(results),positive=sum(x>capital for x in results),
               wallet=balance,reserve=reserve,wealth=balance+reserve,
               carry_hits=sum(r["reason"]=="target" for r in rows),
               dd=dd if case!="withdraw" else None,low=min(r["low"] for r in rows),
               trades=sum(r["count"] for r in rows),fees=sum(r["fees"] for r in rows),
               liqs=sum(r["liqs"] for r in rows),skipped=sum(r["skipped"] for r in rows))
    return stats,rows,tx


def qualify(part):
    base=[r for r in part if r["case"]=="base"]
    costs=[r for r in part if r["case"]=="cost"]
    if len(base)!=len(TRAIN)*2 or len(costs)!=len(base):
        raise ValueError("incomplete selection")
    coverage=min(r["active"]/r["n"] for r in base)
    share=min(sum(r["reset2"] for r in base if r["capital"]==n)/
              sum(r["n"] for r in base if r["capital"]==n) for n in FUNDS)
    dd=max(r["dd"] for r in base)
    worst=min(r["wallet"]/r["capital"] for r in base)
    stressed=min(r["wallet"]/r["capital"] for r in costs)
    eligible=coverage>=.5 and share>=.1 and dd<=60 and worst>=1 and stressed>=.8
    # Blind fallback: balance worst equity retention and drawdown, subject to
    # activity and at least one double for both initial balances.
    score=(eligible,coverage>=.5 and share>0,min(worst,stressed),-dd,share)
    return score,dict(qualified=int(eligible),min_active=coverage,min_hit_rate=share,
                      max_dd=dd,min_terminal=worst,min_stress=stressed)


def choose(rows):
    ranked=[]
    for rule,profile,policy in CONFIGS:
        part=[r for r in rows if (r["rule"],r["profile"],r["policy"])==(rule,profile,policy)]
        score,summary=qualify(part)
        ranked.append((score,dict(rule=rule,profile=profile,policy=policy,**summary)))
    ranked.sort(key=lambda x:x[0],reverse=True)
    ranking=[row for _,row in ranked]
    # The high-hit comparison maximizes the weaker of the two capital hit rates.
    aggressive=max(ranking,key=lambda r:(r["min_hit_rate"],-r["max_dd"],r["min_terminal"]))
    picks=dict(balanced=ranking[0],frequency=aggressive)
    write_csv(DIR/"ranking.csv",ranking)
    (DIR/"locked.json").write_text(json.dumps(picks,indent=2)+"\n")
    print("qualified",sum(r["qualified"] for r in ranking),picks,flush=True)


def run(stage):
    training=stage=="select"
    configs=CONFIGS
    if not training:
        picks=json.loads((DIR/"locked.json").read_text())
        configs=list(dict.fromkeys((d["rule"],d["profile"],d["policy"]) for d in picks.values()))
    summaries,ledger,fills,counts=[],[],[],[]
    for window,months in (TRAIN if training else AUDIT).items():
        original=window!="other"
        limits=LIMITS if original else ALTERNATE
        data={s:load_history(s,months) for s in (SYMBOLS if original else OTHER)}
        signals=detect(data)
        first=(timestamp(months[1])-next(iter(data.values()))[0][0][0])//STEP
        for rule,events in signals.items():
            counts.append(dict(window=window,rule=rule,name=LABELS[rule],
                               raw_signals=sum(first<=i<len(data[s][0]) for i,s,_ in events)))
        cases=["base","cost"] if training else ["base","cost","delay","withdraw","minimum20"]
        for cfg,n,case in product(configs,FUNDS,cases):
            stats,rows,trades=replay(data,signals[cfg[0]],months,cfg,n,limits,case,
                                     details=not training and case in ("base","withdraw"))
            summaries.append(dict(window=window,**stats))
            if not training:
                ledger.extend(dict(window=window,**r) for r in rows)
                fills.extend(dict(window=window,**t) for t in trades)
        print(window,len(summaries),flush=True)
    write_csv(DIR/(stage+".csv"),summaries)
    write_csv(DIR/(stage+"_counts.csv"),counts)
    if training:
        choose(summaries)
    else:
        write_csv(DIR/"months.csv",ledger)
        write_csv(DIR/"fills.csv",fills)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=["select","audit"])
    DIR.mkdir(parents=True,exist_ok=True)
    run(parser.parse_args().stage)
