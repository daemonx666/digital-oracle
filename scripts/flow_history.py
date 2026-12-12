"""Post-hoc replication of the BTC-relative control using only futures prices and volume."""
from __future__ import annotations

from collections import defaultdict, deque
import csv
import gc
from itertools import product
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.flow_study import (DIR, GROUPS, FUNDS, GATES, CUT, END, Replay, load, reference_days,
                                replay, timestamp, write_csv)
from scripts.trend_events import PER_DAY, daily_state, sign
from scripts.trend_study import regimes

THRESHOLDS=(.020,.025,.030)


def relative(symbol,raw,btc):
    """Same 15m signal, independent cooldown per threshold, common clock across trend filters."""
    state=daily_state(raw)
    last=defaultdict(lambda:-1000)
    volume=deque(maxlen=96)
    hits=defaultdict(list)
    for i in range(3,len(raw),3):
        block=raw[i-3:i]
        if None in block:
            volume.clear()
            continue
        size=sum(r[5] for r in block)
        if (len(volume)==96 and i//PER_DAY in state and i%PER_DAY<264
                and raw[i] and raw[i][7] and raw[i-12] and btc[i-12] and btc[i-1]):
            diff=raw[i-1][4]/raw[i-12][1]-btc[i-1][4]/btc[i-12][1]
            if abs(diff)>min(THRESHOLDS) and size>2*max(1e-12,median(volume)):
                direction=state[i//PER_DAY]["consensus"]
                event=(i,symbol,-sign(diff))
                for cutoff in THRESHOLDS:
                    if abs(diff)>cutoff and i-last[cutoff]>=72:
                        last[cutoff]=i
                        hits[cutoff,"all"].append(event)
                        if direction:
                            hits[cutoff,"aligned" if direction==event[-1] else "counter"].append(event)
        volume.append(size)
    return hits


def study(group):
    _,symbols,limits=GROUPS[group]
    origin,start=("2022-10","2023-01") if group=="new" else ("2020-11","2021-01")
    data={s:load(s,origin,"2026-11") for s in symbols if s!="BTCUSDT"}
    btc=load("BTCUSDT",origin,"2026-11")[0]
    engine=Replay(data,reference_days(btc),limits,timestamp(origin))
    variants=defaultdict(list)
    for s,record in data.items():
        for k,events in relative(s,record[0],btc).items():
            variants[k].extend(events)
    with (DIR/f"{group}_audit.csv").open() as f:
        expected={(int(r["capital"]),r["case"]):r for r in csv.DictReader(f) if r["pick"]=="relative"}
    bounds=[start]+[f"{year}-12" for year in range(int(start[:4]),2027)]
    periods=[("carry",start,END)]+[("reset",a,b) for a,b in zip(bounds,bounds[1:])]
    results,conditions=[],[]
    for (threshold,gate),capital,case in product(product(THRESHOLDS,GATES),FUNDS,("base","cost","stress")):
        events={("pair",gate):sorted(variants[threshold,gate])}
        for mode,a,b in periods:
            row,days,_=replay(engine,events,(a,b),("pair",gate,"adaptive"),capital,case,record=mode=="carry")
            if a==CUT and threshold==.025 and gate=="all":
                ref=expected[capital,case]
                for k in ("balance","trades","dd","fees"):
                    if abs(row[k]-float(ref[k]))>1e-5:
                        raise ValueError((group,capital,case,k,row[k],ref[k]))
            results.append(dict(group=group,first=a,until=b,mode=mode,threshold=threshold,**row))
            if mode=="carry" and case=="base":
                conditions.extend(dict(group=group,capital=capital,threshold=threshold,gate=gate,**r)
                                  for r in regimes(days))
    engine.trade.cache_clear()
    print(group,len(results),"recent control reconciled",flush=True)
    return results,conditions


if __name__=="__main__":
    rows,days=[],[]
    for g in GROUPS:
        a,b=study(g)
        rows.extend(a)
        days.extend(b)
        gc.collect()
    write_csv(DIR/"history.csv",rows)
    write_csv(DIR/"history_regimes.csv",days)
