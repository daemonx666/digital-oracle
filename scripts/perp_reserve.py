"""Post-hoc control: remove the original stake once, never redeposit it."""
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.perp_protection_study import (
    BASE, DIR, POLICIES, RULES, STEP, SYMBOLS, WINDOWS, after_month,
    load_history, make_signals, month, timestamp, write_csv,
)


def replay(data, events, months, capital, rule, policy, slip):
    balance=capital
    outside=0
    high=capital
    moved=""
    origin=data[SYMBOLS[0]][0][0][0]
    for m in months[1:]:
        row=month(data,events,(timestamp(m)-origin)//STEP,(after_month(m)-origin)//STEP,
                  balance,RULES[rule][1],POLICIES[policy],slip,
                  cashout_at=None if outside else 2*capital)
        balance=row["cash"]
        high=max(high, outside+row["peak"])
        if row["reason"]=="cashout":
            assert not outside and balance>=2*capital
            balance-=capital
            outside=capital
            moved=m
        yield dict(month=m,withdrawn=outside,remaining=balance,total=balance+outside,
                   peak=high,withdrawal_month=moved,reason=row["reason"])


def main():
    selected=json.loads((DIR/"locked.json").read_text())
    ledger=[]
    for window in ("recent","blind"):
        months=WINDOWS[window]
        data={s:load_history(s,months) for s in SYMBOLS}
        signals=make_signals(data)
        for pick in selected:
            capital=pick["capital"]
            for rule, policy in [(BASE[capital],"legacy"),(pick["rule"],pick["policy"])]:
                for case,slip in [("base",.0002),("cost",.0007)]:
                    for r in replay(data,signals[rule],months,capital,rule,policy,slip):
                        ledger.append(dict(window=window,capital=capital,rule=rule,policy=policy,case=case,**r))
    write_csv(DIR/"reserve.csv",ledger)


if __name__=="__main__":
    main()
