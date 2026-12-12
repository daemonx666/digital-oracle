"""Predefined walk-forward market-state experiment. Only local archives and paper fills."""
from __future__ import annotations

import argparse
import csv
import gc
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.extreme_study import ALTERNATE
from scripts.perp_study import OUT, write_csv
from scripts.regime_signals import PRIMARY, routes
from scripts.small_study import LIMITS
from scripts.trend_archive import HOLDOUT, OTHER, STEP, SYMBOLS, load, timestamp
from scripts.trend_events import PER_DAY
from scripts.trend_replay import Replay, reference_days
from scripts.trend_study import regimes

DIR=OUT/"regime"
# Scenario parameters only, no assertion about current trading permissions.
NEW_LIMITS={"ADAUSDT":(5,1.), "LINKUSDT":(5,.1), "LTCUSDT":(5,.001)}
GROUPS={
    "original":("2020-01",SYMBOLS,LIMITS),
    "other":("2020-11",OTHER,ALTERNATE),
    "new":("2022-10",HOLDOUT,NEW_LIMITS),
}
STARTS={"original":"2021-03","other":"2022-01","new":"2024-01"}
CASES=("base","cost","stress","minimum20")
BUDGETS=("rapid","adaptive")
FUNDS=(10,20)


def attribution(rows):
    """Compare notionals equally: embedded price slippage stays in pre-fee PnL."""
    portions=[float(t["net"])/(float(t["qty"])*float(t["entry"])) for t in rows]
    def mean_bp(field):
        return 10000*sum(float(t[field])/(float(t["qty"])*float(t["entry"])) for t in rows)/len(rows)
    if not rows:
        return dict(pre_fee_bp=None,fees_bp=None,funding_bp=None,net_bp=None,win=None,takes=0,stops=0,liq=0,
                    timeouts=0,pre_fee=0,fees=0,funding=0,net=0)
    net,fee,funding=[sum(float(t[k]) for t in rows) for k in ("net","fees","funding")]
    return dict(pre_fee_bp=mean_bp("net")+mean_bp("fees")-mean_bp("funding"),
                fees_bp=mean_bp("fees"),funding_bp=mean_bp("funding"),net_bp=mean_bp("net"),
                win=100*sum(x>0 for x in portions)/len(rows),
                takes=sum(t["reason"]=="take" for t in rows),stops=sum(t["reason"]=="stop" for t in rows),
                liq=sum(t["reason"]=="liquidation" for t in rows),timeouts=sum(t["reason"]=="timeout" for t in rows),
                pre_fee=net+fee-funding,fees=fee,funding=funding,net=net)


def assess(base,cost,n):
    return (base["retained"]>=2 and base["dd"]<=50 and base["worst_day"]>=-20
            and min(base["up_days"],base["down_days"])>=3 and base["active_months"]>=n/2
            and cost["balance"]>=base["capital"] and not any(
                row["liquidations"] or row["gaps"] for row in (base,cost)))


def timestamp_year(ms):
    return datetime.fromtimestamp(int(ms)/1000,timezone.utc).year


def prior_attribution(engine,events):
    """Check static replay against the previous archived high-risk ledger."""
    report=[]
    with (OUT/"trend"/"dated_trades.csv").open() as fh:
        old=[t for t in csv.DictReader(fh) if t["pick"]=="peak"]
    cfg=("channel","burst",12,"C","rapid")
    def first(m):
        return (timestamp(m)-engine.origin)//STEP
    for capital in FUNDS:
        row,_,fills=engine.run(events,capital,cfg,first("2020-03"),first("2026-12"),dated=True,record=True)
        expected=[t for t in old if int(t["capital"])==capital]
        assert len(fills)==len(expected)
        for a,b in zip(fills,expected):
            assert a["opened"]==int(b["opened"]) and a["symbol"]==b["symbol"]
            assert abs(a["net"]-float(b["net"]))<.00001
        for year in range(2020,2027):
            part=[t for t in fills if timestamp_year(t["opened"])==year]
            report.append(dict(start="carry",capital=capital,year=year,before=part[0]["before"],
                               after=part[-1]["after"],n=len(part),**attribution(part)))
        for y in (2025,2026):
            end=first("2026-12" if y==2026 else "2026-01")
            for amount in (capital,100,500):
                if capital==20 and amount in (100,500):
                    continue
                row,_,part=engine.run(events,amount,cfg,first(f"{y}-01"),end,dated=True,record=True)
                report.append(dict(start="restart",capital=amount,year=y,before=amount,after=row["balance"],
                                   n=len(part),**attribution(part)))
    write_csv(DIR/"attribution.csv",report)


def run(group):
    first,symbols,limits=GROUPS[group]
    data={s:load(s,first,"2026-11") for s in symbols}
    btc=data["BTCUSDT"][0] if group=="original" else load("BTCUSDT",first,"2026-11")[0]
    coverage=[dict(symbol=s,bars=len(raw),missing=len(holes),settlements=len(rates)) for s,(raw,rates,holes) in data.items()]
    engine=Replay(data,reference_days(btc),limits,timestamp(first))
    print(group,coverage,flush=True)
    streams,decisions,labels,pause=routes(engine,btc)
    print("Signals", {k:len(v) for k,v in streams.items()},flush=True)
    if group=="original":
        prior_attribution(engine,streams["static"])
    summary,months,extremes,trades,breakdown=[],[],[],[],[]
    for period,start in (("long",STARTS[group]),("recent","2025-01")):
        begin=(timestamp(start)-engine.origin)//STEP
        end=len(btc)
        n=len({v["date"][:7] for v in engine.labels[begin//PER_DAY:]})
        for (method,events),capital,policy in product(streams.items(),FUNDS,BUDGETS):
            cfg=("state",method,12,"C",policy)
            scenarios={}
            for case in CASES:
                row,days,log=engine.run(events,capital,cfg,begin,end,case=case,dated=True,record=case=="base")
                meta=dict(group=group,period=period,method=method,capital=capital,policy=policy)
                scenarios[case]=row
                summary.append(dict(**{"group":group,"period":period,"method":method,"months":n},**row))
                if case!="base":
                    continue
                extremes.extend(dict(**meta,**r) for r in regimes(days))
                for j,d in enumerate(days):
                    if j==len(days)-1 or days[j+1]["date"][:7]!=d["date"][:7]:
                        months.append(dict(**meta,month=d["date"][:7],balance=d["equity"]))
                for sign,tag in ((1,"bull"),(-1,"bear"),(0,"range")):
                    segment=[t for t in log if labels.get((t["opened"]-engine.origin)//(STEP*PER_DAY))==sign]
                    breakdown.append(dict(**meta,regime=tag,n=len(segment),**attribution(segment)))
                if period=="recent" and method in (PRIMARY,"static","route","rotate"):
                    for t in log:
                        day=(t["opened"]-engine.origin)//(STEP*PER_DAY)
                        trades.append(dict(**meta,regime=labels.get(day),**t))
            for item in summary[-len(CASES):]:
                item["pass_base_cost"]=int(assess(scenarios["base"],scenarios["cost"],n))
    for file,rows in (("summary",summary),("monthly",months),("regimes",extremes),
                      ("states",breakdown),("choices",decisions),("trades",trades),("coverage",coverage)):
        write_csv(DIR/f"{group}_{file}.csv",rows)
    print(group,"done",len(summary),len(trades),flush=True)
    engine.trade.cache_clear()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("groups",choices=list(GROUPS),nargs="+")
    DIR.mkdir(exist_ok=True,parents=True)
    for name in parser.parse_args().groups:
        run(name)
        gc.collect()
