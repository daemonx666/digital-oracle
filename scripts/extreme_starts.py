"""Descriptive entry-date sensitivity. The overlapping starts are not independent."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.extreme_study import (ALTERNATE, DIR, FUNDS, LIMITS, OTHER, PERIOD, SYMBOLS,
                                   detect, load_history, replay, write_csv)


def study():
    out=[]
    for group,universe,limits in [("original",SYMBOLS,LIMITS),("other",OTHER,ALTERNATE)]:
        data={s:load_history(s,PERIOD) for s in universe}
        events=detect(data)["basis"]
        for capital in FUNDS:
            for start in range(1,13):
                # Always use the original data origin to address the same bars.
                span=[PERIOD[0],*PERIOD[start:]]
                for length in sorted(set((len(span)-1,6))):
                    if length>=len(span):
                        continue
                    selected=span[:length+1]
                    row,_,_=replay(data,events,selected,("basis","B","guard"),capital,limits,"base")
                    out.append(dict(window=group,first=selected[1],last=selected[-1],**row))
    write_csv(DIR/"starts.csv",out)


if __name__=="__main__":
    study()
