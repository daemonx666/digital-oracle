"""Reproducible chronological futures strategy study. No exchange credentials."""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from digital_oracle.futures_engine import START, close_position, funding, open_position, pnl, settings
from scripts.perp_archive import MONTHS, SYMBOLS, first_bar, load_history, timestamp
from scripts.perp_signals import NAMES, FILTERS, generate, refine

# All windows begin flat. The preceding month is for causal indicator warmup only.
WINDOWS = {"dev": (1,19), "validation": (19,28), "test": (28,37)}
PERIODS = {"5m":1, "15m":3, "1h":12}
EXITS = {"A":(1,2,240), "B":(1.6,4,720), "C":(2,5,1080), "D":(1.2,3,480)}
STEP = 300000
DAY = 86400000
NOTIONAL = 1000
OUT = Path(__file__).resolve().parents[1] / "research" / "perp"


def execute(symbol, raw, rates, signals, begin, profile, changes, adverse, weight=1.0):
    """Event-driven replay. Changes store per-bar increments, shared across symbols."""
    stop, take, hold = EXITS[profile]
    cfg = settings({"margin": NOTIONAL*weight/2, "leverage":2, "fee":5, "slip":2,
                    "stop":stop, "take":take, "hold":hold})
    trades = []
    available, losses = begin, 0
    for i, side in signals:
        if i < available or i >= len(raw):
            continue
        p = open_position(symbol, side, raw[i][1], raw[i][0], cfg)
        last = min(i+hold//5, len(raw))-1
        previous = 0
        for j in range(i, last+1):
            t,o,h,l,c,_,_,mo,mh,ml,mc = raw[j]
            if j>i and t in rates:
                funding(p, rates[t], mo)
            reason = None
            if (l<=p["stop"] if side==1 else h>=p["stop"]):
                reason = "stop"
                price = min(o,p["stop"]) if side==1 else max(o,p["stop"])
            elif (h>=p["take"] if side==1 else l<=p["take"]):
                reason, price = "take", p["take"]
            elif j==last:
                reason, price = "time", c
            # A second, deliberately harsh drawdown estimate uses the adverse
            # mark extreme, even when the position may already have closed.
            worst = pnl(p, ml if side==1 else mh)+p["funding"]-p["entry_fee"]
            if reason:
                fill = close_position(p, price, t+STEP-1, reason)
                value = fill["net"]
                fill["stress"] = value - (p["entry"]+fill["exit"])*p["qty"]*.0005
                trades.append(fill)
            else:
                value = pnl(p, mc)+p["funding"]-p["entry_fee"]
            changes[j] += value-previous
            adverse[j] += min(worst, value)-previous
            previous = value
            if reason:
                break
        losses = losses+1 if value<0 else 0
        available = j+1
        if losses==3:
            available += ((DAY-(t+STEP)%DAY)%DAY)//STEP
            losses = 0
    return trades


def summarize(trades, changes, adverse, origin, months):
    boundaries = [timestamp(m) for m in months] + [timestamp((MONTHS+["2026-12"])[MONTHS.index(months[-1])+1])]
    peak=balance=START
    drawdown=conservative=0
    monthly = [0.0]*len(months)
    daily = [0.0]*((boundaries[-1]-boundaries[0])//DAY)
    index = 0
    for j in sorted(changes):
        t = origin+j*STEP
        while t>=boundaries[index+1]:
            index+=1
        change = changes[j]
        monthly[index] += change
        daily[(t-boundaries[0])//DAY] += change
        conservative = max(conservative, 1-(balance+adverse[j])/peak)
        balance+=change
        peak = max(peak, balance)
        drawdown = max(drawdown, 1-balance/peak)
    net = sum(t["net"] for t in trades)
    if abs(net-(balance-START))>.00001:
        raise AssertionError("ledger does not reconcile")
    coins = {sym:sum(t["net"] for t in trades if t["symbol"]==sym) for sym in SYMBOLS}
    detail = dict(net=net, pct=net/START*100, dd=drawdown*100, adverse_dd=conservative*100,
                  stress=sum(t["stress"] for t in trades), trades=len(trades),
                  win=100*sum(t["net"]>0 for t in trades)/len(trades) if trades else None,
                  fees=sum(t["fees"] for t in trades), funding=sum(t["funding"] for t in trades),
                  positive_months=sum(v>0 for v in monthly), positive_coins=sum(v>0 for v in coins.values()),
                  ex_top5=net-sum(sorted((t["net"] for t in trades if t["net"]>0),reverse=True)[:5]),
                  worst_month=min(monthly), **coins)
    return detail, monthly, daily


def weekly_resample(daily):
    # Circular seven-day blocks preserve local serial dependence. Conditional
    # on this period and strategy, not a forecast or multiple-testing correction.
    rng = random.Random(20261212)
    n = len(daily)
    doubled = daily*2
    sums = []
    for _ in range(3000):
        total = 0
        for j in range(0,n,7):
            i = rng.randrange(n)
            total += sum(doubled[i:i+min(n-j,7)])
        sums.append(total)
    sums.sort()
    return sums[75],sums[2924]


def qualifies(dev, val):
    return (dev["net"]>0 and val["net"]>0 and max(dev["adverse_dd"],val["adverse_dd"])<=5
            and val["trades"]>=60 and val["stress"]>0 and val["positive_coins"]>=2
            and val["positive_months"]>=5)


def score(dev, val):
    # Compare average monthly profit relative to adverse drawdown. Floor
    # denominator to prevent a strategy with negligible activity dominating.
    return min(dev["net"]/18/max(.5,dev["adverse_dd"]),val["net"]/9/max(.5,val["adverse_dd"]))


def select(dev, validation):
    candidates = []
    for k, d in dev.items():
        v = validation[k]
        if qualifies(d,v):
            candidates.append(k)
    candidates.sort(key=lambda k: -score(dev[k], validation[k]))
    picks = []
    for k in candidates:
        if k[0] not in [p[0] for p in picks]:
            picks.append(k)
        if len(picks)==3:
            break
    return picks, candidates


def write_csv(path, items):
    if not items:
        return
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f,fieldnames=list(items[0]))
        writer.writeheader()
        for row in items:
            writer.writerow({k:round(v,6) if type(v) is float else v for k,v in row.items()})


def study(window, output, selected=()):
    a,b = WINDOWS[window]
    months = MONTHS[a:b]
    history = {s:load_history(s,MONTHS[a-1:b]) for s in SYMBOLS}
    origin = first_bar(MONTHS[a-1])
    begin = (timestamp(months[0])-origin)//STEP
    results, monthly, tracked = {}, [], []

    def evaluate(k, legs):
        changes, adverse = defaultdict(float), defaultdict(float)
        trades = []
        for sym,rule,profile,signals,weight in legs:
            raw,rates = history[sym]
            fills = execute(sym,raw,rates,signals,begin,profile,changes,adverse,weight)
            for t in fills:
                t["rule"]=rule
            trades.extend(fills)
        detail, profits, daily = summarize(trades,changes,adverse,origin,months)
        row = dict(rule=k[0],period=k[1],exit=k[2],name=NAMES.get(k[0],FILTERS.get(k[0],"等权分组")), **detail)
        results[k] = row
        monthly.append(dict(rule=k[0],period=k[1],exit=k[2], **dict(zip(months,profits))))
        if window=="test" and (k in selected or k[0]=="basket"):
            lo,hi=weekly_resample(daily)
            tracked.append(dict(**row,block_low=lo,block_high=hi))
            fields = ("rule","symbol","side","opened","closed","entry","exit","qty","fees","funding","net","stress","reason")
            write_csv(output/("fills_"+"_".join(k)+".csv"),
                      [{f:t[f] for f in fields} for t in sorted(trades,key=lambda t:t["closed"])])
            write_csv(output/("daily_"+"_".join(k)+".csv"),
                      [dict(date=datetime.fromtimestamp((timestamp(months[0])+i*DAY)/1000,timezone.utc).date(),net=v)
                       for i,v in enumerate(daily)])

    basket = []
    for period, size in PERIODS.items():
        signals = {s:generate(raw,size,rates) for s,(raw,rates) in history.items()}
        if period=="1h":
            refine(history,signals)
        for rule in list(NAMES)+(list(FILTERS) if period=="1h" else []):
            profiles = ["A","B"] if rule in NAMES else ["B","C","D"]
            if period=="1h" and rule=="impulse":
                profiles += ["C","D"]
            for profile in profiles:
                k = (rule,period,profile)
                legs = [(s,rule,profile,signals[s][rule],1.0) for s in SYMBOLS]
                evaluate(k,legs)
                if k in selected:
                    basket.extend([(*leg[:4],1/len(selected)) for leg in legs])
        print(window,period,"done",flush=True)
    if len(selected)>1:
        evaluate(("basket","mixed","mix"),basket)
    write_csv(output/(window+".csv"),list(results.values()))
    write_csv(output/(window+"_months.csv"),monthly)
    if window=="test":
        write_csv(output/"selected_test.csv",tracked)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=["select","test","all"])
    parser.add_argument("--out",type=Path,default=OUT)
    args=parser.parse_args()
    out = args.out
    out.mkdir(parents=True,exist_ok=True)
    lock=out/"selection.json"
    if args.stage in ("select","all"):
        dev, val = study("dev",out), study("validation",out)
        selected,candidates=select(dev,val)
        lock.write_text(json.dumps(dict(selected=selected,qualified=candidates),indent=2)+"\n")
        print(f"qualified={len(candidates)} locked={selected}",flush=True)
    if args.stage in ("test","all"):
        selected = [tuple(k) for k in json.loads(lock.read_text())["selected"]]
        study("test",out,selected)


if __name__=="__main__":
    main()
