"""Completed 15-minute bars. Prices, funding and OI have distinct observation clocks."""
from __future__ import annotations

from bisect import bisect_left,bisect_right
from collections import defaultdict,deque
from statistics import median

from scripts.trend_archive import STEP
from scripts.trend_events import daily_state,PER_DAY,sign

LABELS={
    "impulse":"放量延续基线", "confirm":"现货与永续同向", "spot_leads":"现货主动成交领先",
    "perp_fade":"永续单边追价反转", "absorb":"成交失衡被吸收",
    "basis":"极端基差回归", "reentry":"基差回落确认", "divergence":"价差与现货反向",
    "funding":"资金费拥挤反转", "funding_basis":"资金费与基差共振",
    "funding_trend":"逆资金费趋势", "btc_lag":"BTC 先动后跟随",
    "btc_fail":"偏离 BTC 后回归", "btc_align":"BTC 与双市场同向",
    "shock":"独立急涨跌反转", "pair":"相对 BTC 过冲回归",
}
INTEREST={
    "trend":"价格冲击基线", "expand":"增仓延续", "squeeze":"减仓延续",
    "reverse":"价格反转基线", "unwind":"减仓反转", "crowded":"增仓反转",
}
GATES=("all","aligned","counter")


def observed_oi(series,t,delay):
    """No forward fill, no nearest timestamp. Duplicated/conflicting points are absent."""
    if delay<15:
        raise ValueError("minimum OI delay is 15 minutes")
    stamp=t-delay*60000
    if not series:
        return None
    here=series.get(stamp)
    past=series.get(stamp-12*STEP)
    if not here or not past:
        return None
    return here/past-1


def paid_rate(rates,times,t):
    # Funding timestamps are floored to five minutes by the shared reader.
    # Do not use a settlement until at least one further bar has completed.
    hi=bisect_right(times,t-STEP)
    lo=bisect_left(times,t-30*86400000)
    if hi-lo<31 or t-times[hi-1]>9*3600000:
        return 0
    history=sorted(rates[x] for x in times[lo:hi-1])
    latest=rates[times[hi-1]]
    if latest>0 and latest>history[int(.90*len(history))]:
        return 1
    if latest<0 and latest<history[int(.10*len(history))]:
        return -1
    return 0


def detect(symbol,record,btc,spot,oi=None,*,oi_delays=(15,75),oi_cut=.01):
    raw,rates,holes=record
    state=daily_state(raw)
    times=sorted(rates)
    events=defaultdict(list)
    last={}
    count=defaultdict(int)
    history=deque(maxlen=96)
    traded=deque(maxlen=96)
    spotvol=deque(maxlen=96)
    change=deque(maxlen=96)
    prev_z=None

    for i in range(3,len(raw),3):
        group=raw[i-3:i]
        if any(r is None for r in group):
            history.clear()
            prev_z=None
            continue
        t=group[-1][0]+STEP
        samples=[spot.get(row[0]) for row in group]
        count["all_bars"]+=1
        if not all(samples) or any(p[1]<=0 for p in samples):
            history.clear()
            prev_z=None
            continue
        count["matched"]+=1
        size=sum(r[5] for r in group)
        cash_volume=sum(p[1] for p in samples)
        c=group[-1][4]
        basis=c/samples[-1][0]-1
        ret=c/group[0][1]-1
        if len(history)==96:
            mid=median(history)
            width=max(.0006,4*median(abs(b-mid) for b in history))
            z=(basis-mid)/width
            rv=size/max(1e-12,median(traded))
            sv=cash_volume/max(1e-12,median(spotvol))
            threshold=max(.006,3*median(change))
        else:
            z=None
        history.append(basis)
        traded.append(size)
        spotvol.append(cash_volume)
        change.append(abs(ret))
        old_z,prev_z=prev_z,z
        day=i//PER_DAY
        if (z is None or not size or i in holes or day not in state or i%PER_DAY>=22*12
                or not raw[i-12] or not btc[i-12] or not btc[i-1]):
            continue
        count["eligible"]+=1
        side=sign(ret)
        flow=sum(r[6] for r in group)/size-.5
        cash=sum(p[2] for p in samples)/cash_volume-.5
        impulse=abs(ret)>=threshold and rv>=2
        coin_hour=c/raw[i-12][1]-1
        btc_hour=btc[i-1][4]/btc[i-12][1]-1
        lead=sign(btc_hour)
        position=(c-min(r[3] for r in group))/max(1e-12,max(r[2] for r in group)-min(r[3] for r in group))
        funding=paid_rate(rates,times,t)
        direction=state[day]["consensus"]

        def emit(name,d,gate="all"):
            if not d or i-last.get(name,-1000)<72:
                return
            last[name]=i
            events[name,gate].append((i,symbol,d))
            if gate=="all" and direction:
                events[name,"aligned" if d==direction else "counter"].append((i,symbol,d))

        if impulse:
            emit("impulse",side)
            emit("shock",-side)
            if side*flow>.07 and side*cash>.07 and sv>=1.5:
                emit("confirm",side)
                if lead==side and abs(btc_hour)>.005:
                    emit("btc_align",side)
            if side*flow>.1 and side*cash<=0:
                emit("perp_fade",-side)
            if funding==side:
                emit("funding",-side)
            if funding==-side:
                emit("funding_trend",side)
        if sv>2 and abs(cash)>.15 and abs(flow)<.05 and cash*ret>0:
            emit("spot_leads",sign(cash))
        if rv>2 and abs(flow)>.12 and flow*(position-.5)<-.02:
            emit("absorb",-sign(flow))
        if abs(z)>=1 and rv>1.5:
            emit("basis",-sign(z))
            if z*cash<0:
                emit("divergence",-sign(z))
            if sign(z)==funding:
                emit("funding_basis",-sign(z))
        if old_z is not None and abs(old_z)>1 and abs(z)<.5:
            emit("reentry",-sign(old_z))
        if symbol!="BTCUSDT":
            if abs(btc_hour)>.012 and abs(coin_hour)<abs(btc_hour)*.5 and lead*cash>0:
                emit("btc_lag",lead)
            if abs(btc_hour)>.008 and impulse and lead!=side:
                emit("btc_fail",lead)
            if abs(coin_hour-btc_hour)>.025 and rv>2:
                emit("pair",-sign(coin_hour-btc_hour))

        for delay in oi_delays:
            value=observed_oi(oi,t,delay)
            if value is None:
                continue
            count["oi_"+str(delay)]+=1
            if not impulse:
                continue
            # Select OI conditions on the same event clock as the unfiltered
            # control, rather than letting each filter restart its cooldown.
            key="oi"+str(delay)
            if i-last.get(key,-1000)<72:
                continue
            last[key]=i
            for name,d in (("trend",side),("reverse",-side)):
                events[name,key].append((i,symbol,d))
            if abs(value)>=oi_cut:
                events["expand" if value>0 else "squeeze",key].append((i,symbol,side))
                events["crowded" if value>0 else "unwind",key].append((i,symbol,-side))
    return events,dict(count)
