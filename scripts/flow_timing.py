"""Post-selection time sensitivity of the OI contraction continuation signal."""
from __future__ import annotations

from collections import defaultdict
import csv
from itertools import product
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.flow_archive import PRIOR_START, interest_history, spot_history
from scripts.flow_signals import detect, observed_oi
from scripts.flow_study import (DIR, GROUPS, FUNDS, MID, CUT, END, Replay, reference_days, load, replay,
                                timestamp, STEP, write_csv)
from scripts.trend_study import regimes

DELAYS=(15,30,45,60,75,90,105)
CUTS=(.0075,.01,.0125)
PERIODS={"prior":(MID,CUT),"recent":(CUT,END),"carry":(MID,END)}


def buckets(symbol,record,btc,oi,spot):
    events,_=detect(symbol,record,btc,spot,oi,oi_delays=DELAYS,oi_cut=min(CUTS))
    selected=defaultdict(list)
    for delay in DELAYS:
        gate="oi"+str(delay)
        for event in events["squeeze",gate]:
            drop=-observed_oi(oi,record[0][event[0]][0],delay)
            for cut in CUTS:
                if drop>=cut:
                    selected[delay,cut].append(event)
    return selected


def run():
    _,symbols,limits=GROUPS["original"]
    start="2024-10"
    data={s:load(s,start,"2026-11") for s in symbols}
    btc=data["BTCUSDT"][0]
    engine=Replay(data,reference_days(btc),limits,timestamp(start))
    samples=defaultdict(list)
    coverage=[]
    for symbol,record in data.items():
        oi=interest_history(symbol,PRIOR_START)
        for period,(a,b) in PERIODS.items():
            expected=range(timestamp(a),timestamp(b),STEP)
            coverage.append(dict(symbol=symbol,period=period,expected=len(expected),
                                 missing=sum(t not in oi for t in expected)))
        for k,v in buckets(symbol,record,btc,oi,spot_history(symbol)).items():
            samples[k].extend(v)
        print(symbol,"complete",flush=True)
    with (DIR/"oi_audit.csv").open() as f:
        reference={(r['pick'],int(r['capital']),r['case']):r for r in csv.DictReader(f)}
    results,conditions=[],[]
    for delay,cut in product(DELAYS,CUTS):
        gate="oi"+str(delay)
        events={("squeeze",gate):sorted(samples[delay,cut])}
        for period,capital,case in product(PERIODS,FUNDS,("base","cost","stress")):
            cfg=("squeeze",gate,"adaptive")
            row,days,_=replay(engine,events,PERIODS[period],cfg,capital,case,record=case=="base")
            if delay in (15,75) and cut==.01 and period=="recent":
                ref=reference["squeeze_"+gate,capital,case]
                for k in ("balance","trades","dd","fees"):
                    if abs(row[k]-float(ref[k]))>1e-5:
                        raise ValueError((gate,capital,case,k,row[k],ref[k]))
            meta=dict(period=period,delay_minutes=delay,cut=cut)
            results.append(dict(**meta,**row))
            if case=="base":
                conditions.extend(dict(**meta,capital=capital,**r) for r in regimes(days))
    write_csv(DIR/"timing.csv",results)
    write_csv(DIR/"timing_regimes.csv",conditions)
    write_csv(DIR/"timing_coverage.csv",coverage)
    print(len(results),"cases, recent OI paths reconciled",flush=True)


if __name__=="__main__":
    run()
