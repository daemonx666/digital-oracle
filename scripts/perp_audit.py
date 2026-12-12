"""Post-selection audit. Test the fresh/1h/B hypothesis, without tuning."""
from __future__ import annotations

import sys
from collections import defaultdict
from datetime import datetime,timezone
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.perp_archive import EARLY, MONTHS, SYMBOLS, load_history, timestamp
from scripts.perp_study import DAY, STEP, OUT, execute, summarize, weekly_resample, write_csv
from scripts.perp_signals import generate, refine


def audit(period, months):
    changes, adverse = defaultdict(float), defaultdict(float)
    origin = None
    fills = []
    for symbol in SYMBOLS:
        data, rates = load_history(symbol,months)
        origin = data[0][0]
        begin = (timestamp(months[1])-origin)//STEP
        signals = {symbol:generate(data,12,rates)}
        # fresh is a single-instrument signal with no cross-market inputs.
        refine({symbol:(data,rates)},signals)
        fills.extend(execute(symbol,data,rates,signals[symbol]["fresh"],begin,"B",changes,adverse))
    detail, monthly, daily = summarize(fills,changes,adverse,origin,months[1:])
    lo,hi=weekly_resample(daily)
    fields = ("symbol","side","opened","closed","entry","exit","qty","fees","funding","net","stress","reason")
    write_csv(OUT/f"fresh_{period}_fills.csv",[{k:t[k] for k in fields} for t in sorted(fills,key=lambda t:t["closed"])])
    write_csv(OUT/f"fresh_{period}_daily.csv",
              [dict(date=datetime.fromtimestamp((timestamp(months[1])+i*DAY)/1000,timezone.utc).date(),net=v)
               for i,v in enumerate(daily)])
    write_csv(OUT/f"fresh_{period}_months.csv",[dict(zip(months[1:],monthly))])
    print(period,round(detail["pct"],3),round(detail["adverse_dd"],3),detail["trades"],flush=True)
    return dict(window=period,**detail,block_low=lo,block_high=hi)


if __name__=="__main__":
    OUT.mkdir(parents=True,exist_ok=True)
    result = [audit("recent",MONTHS[27:]),audit("continuous",MONTHS),audit("early",EARLY)]
    write_csv(OUT/"audit.csv",result)
