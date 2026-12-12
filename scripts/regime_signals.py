"""Closed-hour signals, forward-only market states and rolling rule selection."""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from math import sqrt

from scripts.trend_events import aggregate, daily_state, event_flags, PER_DAY

TREND = ("burst", "level", "pullback", "reclaim")
RANGE = ("band", "sweep", "absorb")
TITLES = {
    "static": "原波动扩张", "halt": "原策略＋暂停", "route": "固定分流",
    "route_halt": "分流＋暂停", "rotate": "滚动分流", "rotate_halt": "滚动分流＋暂停",
    "short": "90 天敏感性", "long": "365 天敏感性", "flat": "全部空仓",
}
PRIMARY = "rotate_halt"


def context(btc):
    """The state at midnight uses days ending strictly before it."""
    daily = daily_state(btc)
    labels = {}
    pause = set()
    for d in range(1, len(btc)//PER_DAY):
        if d not in daily:
            continue
        a = d*PER_DAY
        prev = btc[a-1][4] / btc[a-PER_DAY][1]-1
        labels[d] = daily[d]["consensus"]
        halted = abs(prev) >= .05
        for i in range(a,a+PER_DAY,12):
            # Only completed prices: last close before the proposed open.
            if i>a and abs(btc[i-1][4]/btc[a][1]-1) >= .03:
                halted = True
            if halted:
                pause.add(i)
    return labels, pause


def triggers(record):
    raw, _, holes = record
    daily = daily_state(raw)
    bars = list(aggregate(raw,12))
    previous = {}
    for i in range(20,len(bars)-1):
        index=(i+1)*12
        d=index//PER_DAY
        ref=daily.get(i*12//PER_DAY)
        if not ref or d not in daily or index in holes:
            continue
        flags=event_flags(bars,i,ref)
        prior=bars[i-20:i]
        b=bars[i]
        if b is None or None in prior:
            continue
        mean=sum(x.c for x in prior)/20
        sd=sqrt(sum((x.c-mean)**2 for x in prior)/20)
        if sd and b.l<mean-2*sd<b.c and b.c>b.o:
            flags["band"]=1
        elif sd and b.h>mean+2*sd>b.c and b.c<b.o:
            flags["band"]=-1
        state=daily[d]
        for name,side in flags.items():
            if not side or name not in TREND+RANGE:
                continue
            if name in TREND:
                if side != state["channel" if name=="burst" else "consensus"]:
                    continue
            if index-previous.get(name,-1000)<72:
                continue
            # Carry over cooldown even for excluded late hours, as in trend_events.
            previous[name]=index
            if index%PER_DAY < 22*12:
                yield index,name,side


def bank(data, labels):
    original=[]
    grouped=defaultdict(list)
    for sym,record in data.items():
        for i,name,side in triggers(record):
            if name=="burst":
                original.append((i,sym,side))
            d=i//PER_DAY
            if d not in labels:
                continue
            regime=labels[d]
            if (regime==side and name in TREND) or (regime==0 and name in RANGE):
                grouped[regime,name].append((i,sym,side))
    return sorted(original), {k:sorted(v) for k,v in grouped.items()}


def shadow(engine, signals):
    """One independent notional book per rule and state, with stressed slippage."""
    obs=[]
    next_open=0
    for i,sym,side in signals:
        if i<next_open:
            continue
        j,net,*_=engine.trade(sym,i,side,"C",.0007)
        price=engine.data[sym][0][i][1]*(1+side*.0007)
        obs.append((j,net/price*10000))
        next_open=j+1
    return obs


def decide(histories, regime, boundary, days):
    """Reward only positive net histories surviving removal of the best fill."""
    scores=[]
    for rule in (RANGE if regime==0 else TREND):
        obs=histories.get((regime,rule),[])
        past=obs[bisect_left(obs,(boundary-days*PER_DAY,)):bisect_left(obs,(boundary,))]
        if len(past)<8:
            continue
        vals=[value for _,value in past]
        edge=(sum(vals)-max(vals))/(len(vals)-1)
        if edge>0:
            scores.append((edge,rule,len(vals)))
    if not scores:
        return "flat",0,0.
    score,rule,count=max(scores)
    return rule,count,score


def routes(engine, btc):
    labels,pause=context(btc)
    original,grouped=bank(engine.data,labels)
    histories={k:shadow(engine,v) for k,v in grouped.items()}
    streams={"static":original, "halt":[s for s in original if s[0] not in pause]}
    decisions=[]
    boundaries=[(d*PER_DAY,v["date"][:7]) for d,v in enumerate(engine.labels)
                if v["date"].endswith("-01")]
    for method,days in (("route",0),("rotate",180),("short",90),("long",365)):
        stream=[]
        for idx,(start,month) in enumerate(boundaries):
            stop=boundaries[idx+1][0] if idx+1<len(boundaries) else len(btc)
            for regime in (-1,0,1):
                if days:
                    rule,n,edge=decide(histories,regime,start,days)
                else:
                    rule,n,edge=("burst" if regime else "band"),0,0.
                candidates=grouped.get((regime,rule),[])
                part=candidates[bisect_left(candidates,(start,)):bisect_left(candidates,(stop,))]
                passed=[s for s in part if s[0] not in pause]
                decisions.append(dict(method=method,month=month,regime=regime,rule=rule,
                                      observations=n,net_trimmed_bp=edge,signals=len(part),allowed=len(passed)))
                stream.extend(part)
        stream.sort()
        filtered=[e for e in stream if e[0] not in pause]
        if method in ("short","long"):
            streams[method]=filtered
        else:
            streams[method]=stream
            streams[method+"_halt"]=filtered
    return streams,decisions,labels,pause
