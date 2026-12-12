"""Causal event definitions. Aggressor imbalance is not liquidation data."""
from __future__ import annotations

from collections import deque
from statistics import median

from scripts.perp_signals import aggregate

LABELS = {
    "jump": "急涨跌延续", "fade": "急涨跌反转",
    "volume": "放量突破", "sweep": "刺破日内区间后收回",
    "failed": "突破后次根回落", "pause": "急涨跌后缩量守位",
    "wave": "连续主动成交冲击延续", "snap": "连续主动成交冲击反转",
    "sync": "多币同步冲击", "isolated": "单币冲击反转",
    "basis": "偏离标记价后回归", "absorb": "异常成交被反向吸收",
}
COOLDOWN = 72  # five-minute bars


def wave(group, unit):
    """Three five-minute bars with a consistent high-volume aggressor."""
    for side in (1,-1):
        if all(r[5] > unit and side*(r[6]-.5*r[5]) >= .1*r[5] and
               side*(r[4]-r[1])>0 for r in group):
            return side
    return 0


def detect(data):
    candles={s:list(aggregate(raw,3)) for s,(raw,_) in data.items()}
    first=next(iter(candles.values()))
    if any(len(bars)!=len(first) or any(v.t!=w.t for v,w in zip(first,bars))
           for bars in candles.values()):
        raise ValueError("unaligned event universe")
    events={k:[] for k in LABELS}
    last={}
    pending={}
    windows={s:deque(bars[:96],maxlen=96) for s,bars in candles.items()}

    def emit(name,s,side):
        if entry-last.get((name,s),-COOLDOWN)>=COOLDOWN:
            events[name].append((entry,s,side))
            last[name,s]=entry

    for i in range(96,len(first)):
        entry=3*(i+1)
        impulses={}
        for s,bars in candles.items():
            b=bars[i]
            prev=windows[s]
            setup=pending.pop(s,None)
            if setup:
                side,edge,burst=setup
                if (b.c-edge)*side<0:
                    emit("failed",s,-side)
                elif b.v<burst.v*.6 and (b.c-(burst.o+burst.c)*.5)*side>0:
                    emit("pause",s,side)
            # Baselines only use the prior 24 hours. Shorts and longs use
            # symmetric thresholds, expressed in units of the previous range.
            atr=sum(x.h-x.l for x in prev)/96
            if atr<=0:
                prev.append(b)
                continue
            if b.h-b.l < 1.5*atr or b.v<=0:
                prev.append(b)
                continue
            vol=median(x.v for x in prev)
            hi=max(x.h for x in prev)
            lo=min(x.l for x in prev)
            prev.append(b)
            if vol<=0 or b.v < 3*vol:
                continue
            loc=(b.c-b.l)/(b.h-b.l)
            side=1 if b.c>b.o else -1
            body=abs(b.c-b.o)
            if b.h>hi and b.c<hi and loc<.3:
                emit("sweep",s,-1)
            elif b.l<lo and b.c>lo and loc>.7:
                emit("sweep",s,1)
            imbalance=b.buy/b.v-.5
            if imbalance>.12 and loc<.25:
                emit("absorb",s,-1)
            elif imbalance<-.12 and loc>.75:
                emit("absorb",s,1)
            if body>=1.5*atr and side*(loc-.5)>.25:
                if b.c>hi or b.c<lo:
                    emit("volume",s,side)
                    pending[s]=(side,hi if side>0 else lo,b)
                if body>=2*atr and body/b.o>=.008:
                    impulses[s]=side
                    emit("jump",s,side)
                    emit("fade",s,-side)
                    if side*(b.c/b.mark-1)>.0006:
                        emit("basis",s,-side)
            burst_side=wave(data[s][0][entry-3:entry],vol/3)
            if burst_side and body>=1.5*atr:
                emit("wave",s,burst_side)
                emit("snap",s,-burst_side)
        for s,side in impulses.items():
            if sum(x==side for x in impulses.values())>=2:
                emit("sync",s,side)
            elif len(impulses)==1:
                emit("isolated",s,-side)
    return {k:sorted(v) for k,v in events.items()}
