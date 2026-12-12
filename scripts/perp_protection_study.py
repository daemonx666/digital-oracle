"""Two-stage study of protection policies. The final year cannot change selection."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.perp_archive import BLIND, EARLY, MONTHS, SYMBOLS, after_month, load_history, timestamp
from scripts.perp_protection import POLICIES, month
from scripts.perp_study import OUT, STEP, write_csv
from scripts.small_study import FUNDS, events_for, signal_set

DIR = OUT/"protection"
WINDOWS = {"train":MONTHS[:28], "check":EARLY, "recent":MONTHS[27:], "blind":BLIND}
# Keys include the exit profile used by the previous study.
RULES = {
    "push":("1h","C"), "nr7":("15m","B"), "fresh":("1h","B"),
    "sync":("1h","B"), "shock":("15m","B"), "climax":("1h","B"),
    "aligned":("15m","B"), "rejection":("1h","B"),
}
BASE = {10:"push",20:"nr7"}


def make_signals(data):
    output = {}
    for interval in ("1h","15m"):
        signals = signal_set(data,interval)
        for sym,rules in signals.items():
            raw = data[sym][0]
            if interval == "15m":
                # Require the prior 24h move and the last closed 1h move to agree.
                rules["aligned"] = [(i,side) for i,side in rules["nr7"] if i>300
                    and side*(raw[i-1][4]-raw[i-289][4])>0
                    and side*(raw[i-1][4]-raw[i-13][4])>0]
            else:
                # Large outside wick plus same-direction recovery above/below
                # the prior close. Never uses future liquidation snapshots.
                hits=[]
                for i in range(300,len(raw),12):
                    window=raw[i-12:i]
                    past=raw[i-300:i-12]
                    high,low=max(b[2] for b in window),min(b[3] for b in window)
                    c=window[-1][4]
                    if high<=low or sum(b[5] for b in window)*12<=sum(b[5] for b in past):
                        continue
                    location=(c-low)/(high-low)
                    if location>.7 and low<min(b[3] for b in past) and c>past[-1][4]:
                        hits.append((i,1))
                    if location<.3 and high>max(b[2] for b in past) and c<past[-1][4]:
                        hits.append((i,-1))
                rules["rejection"]=hits
        for name,(period,_) in RULES.items():
            if period==interval:
                output[name]=events_for(signals,name)
    return output


def simulate(data, events, months, capital, rule, policy, case, record=False):
    """Monthly resets and no-refill paths. All orders are simulated."""
    origin = data[SYMBOLS[0]][0][0][0]
    balance = capital
    high = capital
    max_dd = 0.
    ledger, trades = [], []
    labels = dict(capital=capital,rule=rule,policy=policy,case=case)
    args = dict(profile=RULES[rule][1],policy=POLICIES[policy],
                slip=.0007 if case=="cost" else .0002,relaxed=case=="min5")
    for m in months[1:]:
        start=(timestamp(m)-origin)//STEP
        end=(after_month(m)-origin)//STEP
        reset=month(data,events,start,end,capital,**args)
        log=[] if record else None
        follow=month(data,events,start,end,balance,log=log,**args)
        balance=follow["cash"]
        # Prior months' peaks versus this month's trough, OR chronological
        # peak-to-trough within this month. Do not combine reversed extremes.
        max_dd=max(max_dd,100*(1-follow["low"]/high),follow["drawdown"])
        high=max(high,follow["peak"])
        ledger.append(dict(**labels,month=m,reset=reset["cash"],reason=reset["reason"],
                           reset_dd=reset["drawdown"],reset_count=reset["trades"],
                           balance=balance,carry_count=follow["trades"],carry_low=follow["low"],
                           fees=follow["fees"],liquidations=follow["liquidations"],
                           carry_reason=follow["reason"],carry_dd=max_dd))
        if log:
            trades.extend(dict(**labels,month=m,**trade) for trade in log)
    resets=[r["reset"] for r in ledger]
    row=dict(**labels,n=len(resets),x2=sum(x>=2*capital for x in resets),
             x3=sum(x>=3*capital for x in resets),half=sum(x<=.5*capital for x in resets),
             positive=sum(x>capital for x in resets),middle=median(resets),worst=min(resets),
             best=max(resets),active=sum(r["reset_count"]>0 for r in ledger),
             carry=balance,carry_dd=max_dd,carry_worst=min(r["carry_low"] for r in ledger),
             carry_fees=sum(r["fees"] for r in ledger),carry_count=sum(r["carry_count"] for r in ledger),
             carry_liqs=sum(r["liquidations"] for r in ledger),
             carry_hits=sum(r["carry_reason"]=="target" for r in ledger))
    return row,ledger,trades


def passes(r):
    return (r["active"]>=.75*r["n"] and r["x2"]>=.1*r["n"] and
            r["half"]<=.1*r["n"] and r["middle"]>=r["capital"] and
            r["carry"]>=r["capital"] and r["carry_dd"]<=60)


def select(rows):
    choices=[]
    for capital in FUNDS:
        scores=[]
        for rule in RULES:
            for policy in POLICIES:
                part=[r for r in rows if (r["capital"],r["rule"],r["policy"])==(capital,rule,policy)]
                base=[r for r in part if r["case"]=="base"]
                stress=[r for r in part if r["case"]=="cost"]
                if len(base)!=2 or len(stress)!=2:
                    raise ValueError("incomplete screen")
                good=all(passes(r) for r in base) and all(r["carry"]>=.8*capital for r in stress)
                # If none qualify, retain a named diagnostic, not a claimed winner.
                # Require a double in each base window and prioritize worst carry
                # (including stress) over a lucky outlier in one regime.
                score=(good, all(r["x2"]>0 and r["active"]>=.75*r["n"] for r in base),
                       min(r["carry"]/capital for r in part),-max(r["carry_dd"] for r in base),
                       min(r["x2"]/r["n"] for r in base))
                scores.append((score,rule,policy))
        score,rule,policy=max(scores)
        choices.append(dict(capital=capital,rule=rule,policy=policy,qualified=bool(score[0]),
                            total_passed=sum(int(v[0][0]) for v in scores)))
    return choices


def study(stage, selected=()):
    rows, ledger, trades = [], [], []
    train=stage=="select"
    for window in (["train","check"] if train else ["recent","blind"]):
        months=WINDOWS[window]
        data={s:load_history(s,months) for s in SYMBOLS}
        signals=make_signals(data)
        for capital in FUNDS:
            if train:
                candidates=[(rule,policy) for rule in RULES for policy in POLICIES]
            else:
                winner=next(s for s in selected if s["capital"]==capital)
                # Keep all individual protection ablations for the old entry
                # rule, plus the exact new selection and its unprotected control.
                candidates=list(dict.fromkeys([(BASE[capital],p) for p in POLICIES]+[
                    (winner["rule"],"legacy"),(winner["rule"],winner["policy"])]))
            for rule,policy in candidates:
                for case in (["base","cost","min5"] if window=="blind" else ["base","cost"]):
                    keep=not train and case=="base" and (
                        (rule,policy)==(BASE[capital],"legacy") or
                        (rule,policy)==(winner["rule"],winner["policy"]))
                    row,detail,tx=simulate(data,signals[rule],months,capital,rule,policy,case,keep)
                    rows.append(dict(window=window,**row))
                    if keep:
                        ledger.extend(dict(window=window,**r) for r in detail)
                        trades.extend(dict(window=window,**t) for t in tx)
        print(window,len(rows),flush=True)
    write_csv(DIR/(stage+".csv"),rows)
    if train:
        picks=select(rows)
        (DIR/"locked.json").write_text(json.dumps(picks,indent=2)+"\n")
        print(picks)
    else:
        write_csv(DIR/"months.csv",ledger)
        write_csv(DIR/"trades.csv",trades)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=("select","audit"))
    stage=parser.parse_args().stage
    DIR.mkdir(parents=True,exist_ok=True)
    study(stage,json.loads((DIR/"locked.json").read_text()) if stage=="audit" else ())
