"""Monthly reset and continuous paper-only small-account experiments."""
from __future__ import annotations

import json
import sys
from bisect import bisect_left
from math import floor
from pathlib import Path
from statistics import median

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.perp_archive import SYMBOLS, MONTHS, EXTRA, load_history, timestamp, after_month
from scripts.perp_signals import NAMES, FILTERS, generate, refine
from scripts.perp_study import EXITS, OUT, PERIODS, STEP, write_csv

# Scenarios only. These are NOT verified historic exchange-specific filters.
LIMITS = {"BTCUSDT":(100,.001), "ETHUSDT":(20,.001), "SOLUSDT":(5,.01)}
RISK = {"R1":(10,.50), "R2":(20,.50), "R3":(20,.90), "R4":(40,.75)}
FUNDS = (10,20)
MMR = .01
DIR = OUT/"small"


def signal_set(data,period):
    size = PERIODS[period]
    rules = {s:generate(raw,size,rates) for s,(raw,rates) in data.items()}
    if period=="1h":
        refine(data,rules)
    return rules


def run(data, events, begin, end, capital, risk, profile, slip=.0002, fee=.0005):
    """Use one wallet, one position, no averaging down and no intra-month top-ups."""
    stop,take,hold=EXITS[profile]
    leverage,budget=RISK[risk]
    cash=peak=low=best=capital
    dd=fees=paid=0.
    available=begin
    liquidations=skipped=trades=0
    for pos in range(bisect_left(events,(begin,)),len(events)):
        i,s,side=events[pos]
        if i>=end:
            break
        if i<available:
            continue
        raw,rates=data[s]
        entry=raw[i][1]*(1+side*slip)
        minimum,step=LIMITS[s]
        qty=floor(cash*budget*leverage/(entry*step))*step
        amount=qty*entry
        if qty<=0 or min(amount,qty*raw[i][7])<minimum or amount*(1/leverage+fee)>cash:
            skipped+=1
            continue
        margin=amount/leverage
        stop_px=entry*(1-side*stop/100)
        target=entry*(1+side*take/100)
        last=min(end,i+hold//5)-1
        funding=0.
        for j in range(i,last+1):
            t,o,h,l,c,_,_,mo,mh,ml,mc=raw[j]
            if j>i and t in rates:
                funding-=side*mo*qty*rates[t]
            adverse=ml if side==1 else mh
            value=funding+side*qty*(adverse-entry)
            liquidated=margin+value<=MMR*adverse*qty
            worst=cash-margin-fee*amount if liquidated else cash+value-fee*amount
            low=min(low,worst)
            dd=max(dd,1-worst/peak)
            if liquidated:
                liquidations+=1
                net=-margin-fee*amount
                fees+=fee*amount
                break
            if (l<=stop_px if side==1 else h>=stop_px):
                exit_px=min(o,stop_px) if side==1 else max(o,stop_px)
            elif (h>=target if side==1 else l<=target):
                exit_px=target
            elif j==last:
                exit_px=c
            else:
                peak=max(peak,cash+side*qty*(mc-entry)+funding-fee*amount)
                continue
            exit_px*=1-side*slip
            cost=fee*(amount+qty*exit_px)
            fees+=cost
            net=max(-margin-fee*amount,side*qty*(exit_px-entry)+funding-cost)
            break
        cash+=net
        paid+=funding
        best=max(best,cash)
        low=min(low,cash)
        peak=max(peak,cash)
        dd=max(dd,1-cash/peak)
        trades+=1
        available=j+1
        if cash*budget*leverage<min(v[0] for v in LIMITS.values()):
            break
    return dict(cash=cash, multiple=cash/capital, best=best/capital, low=low/capital, dd=dd*100,
                trades=trades, liquidations=liquidations, skipped=skipped,
                blocked=int(cash*budget*leverage<min(v[0] for v in LIMITS.values())),
                fees=fees,funding=paid)


def summary(rows):
    mult=[r["multiple"] for r in rows]
    return dict(months=len(mult),ever2=sum(r["best"]>=2 for r in rows),x2=sum(v>=2 for v in mult),
                x3=sum(v>=3 for v in mult),x5=sum(v>=5 for v in mult),x10=sum(v>=10 for v in mult),
                median=median(mult),worst=min(mult),best=max(mult),loss=sum(v<1 for v in mult),
                half=sum(v<=.5 for v in mult),dip_half=sum(r["low"]<=.5 for r in rows),
                liq_months=sum(r["liquidations"]>0 for r in rows),blocked=sum(r["blocked"] for r in rows),
                max_dd=max(r["dd"] for r in rows),trades=sum(r["trades"] for r in rows))


def rank(r):
    return (-r["x2"], r["half"], -r["median"],r["max_dd"])


def monthly(data,events,months,capital,risk,profile,slip=.0002):
    origin=data[SYMBOLS[0]][0][0][0]
    def index(t):
        return (t-origin)//STEP
    return [dict(month=m, **run(data,events,index(timestamp(m)),index(after_month(m)),
                                capital,risk,profile,slip)) for m in months]


def params(period):
    for rule in list(NAMES)+(list(FILTERS) if period=="1h" else []):
        profiles = ["A","B"] if rule in NAMES else ["B","C","D"]
        if period=="1h" and rule=="impulse":
            profiles+=["C","D"]
        for profile in profiles:
            yield rule,profile


def events_for(signals,rule):
    return sorted((i,s,side) for s in SYMBOLS for i,side in signals[s][rule])


def screen():
    train=MONTHS[:28]
    data={s:load_history(s,train) for s in SYMBOLS}
    results=[]
    for period in PERIODS:
        signals=signal_set(data,period)
        for rule,profile in params(period):
            events=events_for(signals,rule)
            for risk in RISK:
                for capital in FUNDS:
                    values=monthly(data,events,train[1:],capital,risk,profile)
                    results.append(dict(rule=rule,period=period,exit=profile,risk=risk,capital=capital,
                                        name=NAMES.get(rule,FILTERS.get(rule)),**summary(values)))
        print(period,len(results),flush=True)
    chosen=[]
    for capital in FUNDS:
        for risk in RISK:
            pool=[r for r in results if r["capital"]==capital and r["risk"]==risk]
            chosen.append(min(pool,key=rank))
    write_csv(DIR/"screen.csv",results)
    for r in chosen:
        r["primary"]=int(r is min([v for v in chosen if v["capital"]==r["capital"]],key=rank))
    (DIR/"locked.json").write_text(json.dumps(chosen,ensure_ascii=False,indent=2)+"\n")
    print([(r["capital"],r["risk"],r["rule"],r["x2"]) for r in chosen if r["primary"]])


def audit():
    chosen=json.loads((DIR/"locked.json").read_text())
    summary_rows, details=[],[]
    for group,months in [("recent",MONTHS[27:]),("extra",EXTRA[:7])]:
        data={s:load_history(s,months) for s in SYMBOLS}
        begin=(timestamp(months[1])-data[SYMBOLS[0]][0][0][0])//STEP
        for period in sorted({c["period"] for c in chosen}):
            signals=signal_set(data,period)
            for c in chosen:
                if c["period"]!=period:
                    continue
                meta={k:c[k] for k in ("rule","period","exit","risk","capital","primary","name")}
                events=events_for(signals,c["rule"])
                args=(c["capital"],c["risk"],c["exit"])
                values=monthly(data,events,months[1:],*args)
                stress=monthly(data,events,months[1:],*args,slip=.0007)
                continuous=run(data,events,begin,len(data[SYMBOLS[0]][0]),*args)
                summary_rows.append(dict(**meta,group=group,**summary(values),stress_x2=summary(stress)["x2"],
                                         continuous=continuous["cash"],continuous_dd=continuous["dd"],
                                         continuous_blocked=continuous["blocked"]))
                for val in values:
                    details.append(dict(**meta,group=group,**val))
        print(group,len(summary_rows),flush=True)
    write_csv(DIR/"audit.csv",summary_rows)
    write_csv(DIR/"months.csv",details)


if __name__=="__main__":
    DIR.mkdir(parents=True,exist_ok=True)
    {"screen":screen,"audit":audit}[sys.argv[1]]()
