"""Single wallet replay with daily flat close and non-repeating realized milestones."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from math import floor

from scripts.perp_protection import LEV, MMR, FEE
from scripts.perp_study import EXITS
from scripts.trend_archive import STEP, timestamp
from scripts.trend_events import PER_DAY

NOTIONAL_CHANGE=timestamp("2023-11")+34*3600000  # 2023-11-02 10:00 UTC
BUDGETS={"steady":.04,"adaptive":.08,"rapid":.20}


def date(t):
    return datetime.fromtimestamp(t/1000,timezone.utc).date().isoformat()


def reference_days(raw):
    """Labels are for attribution only. Do not use a day's final return for entry."""
    rows=[]
    for i in range(0,len(raw),PER_DAY):
        if not raw[i] or not raw[i+PER_DAY-1]:
            raise ValueError("BTC daily boundary missing")
        c=raw[i+PER_DAY-1][4]
        move=c/raw[i][1]-1
        month=c/raw[i-29*PER_DAY-1][4]-1 if i>=30*PER_DAY else 0.
        rows.append(dict(date=date(raw[i][0]),btc=move*100,btc30=month*100,
                         regime="up" if move>=.05 else "down" if move<=-.05 else "normal"))
    return rows


def unit_trade(record, start, side, profile, slip):
    """One unit of coin. Cache price path separately from position sizing."""
    raw,rates,holes=record
    stop,take,hold=EXITS[profile]
    entry=raw[start][1]*(1+side*slip)
    loss=entry*(1-side*stop/100)
    goal=entry*(1+side*take/100)
    last=min((start//PER_DAY+1)*PER_DAY,start+hold//5,len(raw))-1
    margin=entry/LEV
    cost=entry*FEE
    carry=high=low=0.
    dips=[]
    for j in range(start,last+1):
        if j in holes:
            net=-margin-cost
            reason="gap"
            break
        t,o,h,l,c,_,_,mo,mh,ml,mc=raw[j]
        if j>start and t in rates:
            carry-=side*mo*rates[t]
        adverse=ml if side==1 else mh
        unreal=side*(adverse-entry)+carry
        if margin+unreal<=MMR*adverse:
            net=-margin-cost
            reason="liquidation"
            break
        worst=unreal-cost
        low=min(worst,low)
        if not dips or high>dips[-1][0]:
            dips.append((high,worst))
        elif worst<dips[-1][1]:
            dips[-1]=(high,worst)
        if (l<=loss if side==1 else h>=loss):
            exit_price=min(o,loss) if side==1 else max(o,loss)
            reason="stop"
        elif (h>=goal if side==1 else l<=goal):
            exit_price=goal
            reason="take"
        elif j==last:
            exit_price=c
            reason="timeout"
        else:
            high=max(high,side*(mc-entry)+carry-cost)
            continue
        exit_price*=1-side*slip
        cost+=exit_price*FEE
        net=max(-margin-entry*FEE,side*(exit_price-entry)+carry-cost)
        break
    dips.append((high,net))
    return j,net,min(low,net),max(high,net),dips,reason,cost,carry


class Ledger:
    def __init__(self, capital):
        self.initial=self.balance=self.high=self.trough=self.realized_peak=capital
        self.drawdown=self.fees=self.funding=0.
        self.levels=[]
        self.trades=self.wins=self.loss_streak=0
        self.reasons=Counter()

    def apply(self, path, qty, stamp):
        end,net,low,high,dips,reason,cost,carry=path
        for pk,lo in dips:
            self.drawdown=max(self.drawdown,1-(self.balance+lo*qty)/max(self.high,self.balance+pk*qty))
        self.trough=min(self.trough,self.balance+low*qty)
        self.high=max(self.high,self.balance+high*qty)
        self.balance+=net*qty
        self.realized_peak=max(self.realized_peak,self.balance)
        self.fees+=cost*qty
        self.funding+=carry*qty
        self.trades+=1
        self.wins+=net>0
        self.loss_streak=self.loss_streak+1 if net<0 else 0
        self.reasons[reason]+=1
        while self.balance>=self.initial*(2**(len(self.levels)+1)):
            self.levels.append(stamp)


class Replay:
    def __init__(self, data, labels, limits, origin):
        self.data=data
        self.labels=labels
        self.limits=limits
        self.origin=origin
        self.trade=lru_cache(maxsize=32000)(
            lambda s,i,side,p,slip:unit_trade(self.data[s],i,side,p,slip))

    def run(self, events, capital, config, begin, end, *, case="base", record=False, harvest=False, dated=False):
        trend,entry,size,profile,policy=config
        slip=.0007 if case in ("cost","stress") else .0002
        delay=int(case in ("delay","stress"))
        wallet=Ledger(capital)
        reserve=0.
        cycle_peak=capital
        sweeps=[]
        next_open=begin
        active=Counter()
        day_pnl=Counter()
        log=[]
        skipped=0
        month=""
        for signal,s,side in events:
            i=signal+delay
            if signal<begin or i<next_open or i in self.data[s][2]:
                continue
            if i>=end:
                break
            day=i//PER_DAY
            # Do not cross a UTC date when comparing delayed entries.
            if day!=signal//PER_DAY or i%PER_DAY>=22*12:
                continue
            key=self.labels[day]["date"][:7]
            stake=wallet.balance-reserve
            if key!=month:
                month=key
                month_open=stake
                month_peak=month_open
            risk=BUDGETS[policy]
            if policy=="adaptive":
                if wallet.loss_streak>=2:
                    risk*=.5
                if abs(self.labels[day-1]["btc"])>=5:
                    risk*=.5
                if stake<.8*cycle_peak:
                    risk*=.5
            cap=stake*risk
            if policy!="rapid":
                protected=max(.75*month_open,month_open+.4*(month_peak-month_open)
                            if month_peak>=1.4*month_open else 0)
                cap=min(cap,max(0.,stake-protected))
            notional=min(5000.,stake*18,cap/(EXITS[profile][0]/100+2*(FEE+slip)))
            raw=self.data[s][0]
            px=raw[i][1]*(1+side*slip)
            minimum,step=self.limits[s]
            if dated and s in ("BTCUSDT","ETHUSDT") and raw[i][0]<NOTIONAL_CHANGE:
                minimum=5
            if case=="minimum20":
                minimum=max(20,minimum)
            qty=floor(notional/(step*px))*step
            if qty<=0 or qty*min(px,raw[i][7])<minimum or qty*px*(1/LEV+FEE)>stake:
                skipped+=1
                continue
            path=self.trade(s,i,side,profile,slip)
            j,net,_,_,_,reason,fee,funding=path
            if j>=end:
                raise ValueError("trades must end before the daily boundary")
            prev=wallet.balance
            closed=self.origin+(j+1)*STEP-1
            wallet.apply(path,qty,closed)
            month_peak=max(month_peak,wallet.balance-reserve)
            cycle_peak=max(cycle_peak,wallet.balance-reserve)
            if harvest and wallet.balance-reserve>=2*capital:
                reserve=wallet.balance-capital
                sweeps.append(closed)
                cycle_peak=month_peak=month_open=capital
            day_pnl[day]+=net*qty
            next_open=j+1
            if policy!="rapid" and wallet.loss_streak>=3:
                next_open=max(next_open,(day+1)*PER_DAY)
            if record:
                log.append(dict(symbol=s,side=side,opened=raw[i][0],closed=closed,entry=px,
                                qty=qty,before=prev,after=wallet.balance,net=net*qty,fees=fee*qty,
                                funding=funding*qty,reason=reason,rounds=len(wallet.levels)))
        days=[]
        running=capital
        monthly={}
        min_day=0.
        for d in sorted(day_pnl):
            change=day_pnl[d]
            min_day=min(min_day,change/running)
            regime=self.labels[d]["regime"]
            active[regime]+=1
            m=self.labels[d]["date"][:7]
            monthly.setdefault(m,[running,running])[1]=running+change
            running+=change
        if abs(running-wallet.balance)>.00001:
            raise ValueError("daily P&L mismatch")
        if record:
            running=capital
            for d in range(begin//PER_DAY,end//PER_DAY):
                change=day_pnl.get(d,0.)
                days.append(dict(**self.labels[d],active=int(d in day_pnl),
                                 equity=running+change,pnl=change,pct=100*change/running))
                running+=change
        levels=wallet.levels
        row=dict(trend=trend,entry=entry,minutes=size*5,exit=profile,policy=policy,capital=capital,
                 case=case,balance=wallet.balance,net_pct=100*(wallet.balance/capital-1),
                 peak=wallet.realized_peak,min_equity=wallet.trough,dd=100*wallet.drawdown,
                 rounds=len(levels),retained=sum(wallet.balance>=capital*(2**k) for k in range(1,len(levels)+1)),
                 times="|".join(date(t) for t in levels),trades=wallet.trades,skipped=skipped,
                 win_pct=100*wallet.wins/wallet.trades if wallet.trades else None,
                 fees=wallet.fees,funding=wallet.funding,liquidations=wallet.reasons["liquidation"],
                 gaps=wallet.reasons["gap"],active_months=len(monthly),up_days=active["up"],
                 down_days=active["down"],positive_months=sum(b>a for a,b in monthly.values()),
                 doubled_months=sum(b>=2*a for a,b in monthly.values()),worst_day=100*min_day)
        if harvest:
            row.update(cycles=len(sweeps),reserve=reserve,wallet=wallet.balance-reserve,
                       sweep_dates="|".join(date(t) for t in sweeps))
        return row,days,log
