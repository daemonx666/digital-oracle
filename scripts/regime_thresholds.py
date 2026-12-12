"""Post-hoc selection threshold perturbation; no retuning of the original choices."""
import gc
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.regime_study import (DIR, GROUPS, FUNDS, BUDGETS, PRIMARY, STEP, Replay,
                                  load, reference_days, routes, timestamp, write_csv)
from scripts.regime_signals import PER_DAY


def run(group):
    first,symbols,limits=GROUPS[group]
    data={s:load(s,first,"2026-11") for s in symbols}
    btc=data["BTCUSDT"][0] if group=="original" else load("BTCUSDT",first,"2026-11")[0]
    engine=Replay(data,reference_days(btc),limits,timestamp(first))
    streams,decisions,states,_=routes(engine,btc)
    edges={(r["method"],r["month"],r["regime"]):r["net_trimmed_bp"] for r in decisions}
    start=(timestamp("2025-01")-engine.origin)//STEP
    out=[]
    for method in ("short",PRIMARY,"long"):
        table="rotate" if method==PRIMARY else method
        signals=streams[method]
        def score(i):
            d=i//PER_DAY
            return edges[table,engine.labels[d]["date"][:7],states[d]]
        for threshold in (0,.01,1,5):
            selected=[ev for ev in signals if ev[0]>=start and score(ev[0])>threshold]
            for n in FUNDS:
                for policy in BUDGETS:
                    row,_,_=engine.run(selected,n,("state",method,12,"C",policy),
                                       start,len(btc),dated=True)
                    out.append(dict(group=group,threshold=threshold,**row))
    write_csv(DIR/f"{group}_thresholds.csv",out)
    engine.trade.cache_clear()
    print(group,len(out),flush=True)


if __name__=="__main__":
    for group in GROUPS:
        run(group)
        gc.collect()
