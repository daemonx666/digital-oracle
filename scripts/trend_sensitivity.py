"""Post-hoc sensitivity to small starting-balance and minimum-notional changes."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.trend_study import DIR, market, write_csv, periods, TEST


def simulate():
    engine,events,_=market("2020-01","2026-11")
    picks={**json.loads((DIR/"locked.json").read_text()),**json.loads((DIR/"controls.json").read_text())}
    _,begin,end=list(periods(engine,TEST))[1]
    rows,ledger=[],[]
    for pick,info in picks.items():
        cfg=tuple(info["config"])
        for capital in range(9,22):
            for dated in (False,True):
                for case in ("base","cost","stress"):
                    if not dated and case!="base":
                        continue
                    for harvest in (False,True):
                        keep=dated and case=="base" and not harvest and capital in (10,20)
                        row,_,fills=engine.run(events[cfg[:3]],capital,cfg,begin,end,case=case,
                                               record=keep,harvest=harvest,dated=dated)
                        row.setdefault("cycles",0)
                        row.setdefault("wallet",row["balance"])
                        row.setdefault("reserve",0.)
                        row.setdefault("sweep_dates","")
                        rows.append(dict(pick=pick,dated=int(dated),harvest=int(harvest),**row))
                        ledger.extend(dict(pick=pick,capital=capital,**f) for f in fills)
    write_csv(DIR/"sensitivity.csv",rows)
    write_csv(DIR/"dated_trades.csv",ledger)


if __name__=="__main__":
    simulate()
