"""Long-horizon filters use only complete UTC days. Intraday events enter next bar."""
from collections import defaultdict

from scripts.perp_signals import Bar

PER_DAY = 288
FILTERS = ("ma","momentum","channel","consensus","market")
ENTRIES = ("retest","pullback","squeeze","sweep","accel","reclaim","inside","absorb","level","burst")
LABELS = {"ma":"双均线斜率","momentum":"多周期动量","channel":"月度通道","consensus":"趋势共识",
          "market":"大盘共振","retest":"突破回踩","pullback":"缩量回撤","squeeze":"收缩突破",
          "sweep":"逆向假突破","accel":"顺势放量","reclaim":"收复均价","inside":"内包线突破",
          "absorb":"反向成交吸收","level":"前日高低突破","burst":"波动扩张"}


def aggregate(raw, size):
    for i in range(0,len(raw),size):
        block=raw[i:i+size]
        if len(block)!=size or any(r is None for r in block):
            yield None
            continue
        yield Bar(block[0][0],block[0][1],max(r[2] for r in block),min(r[3] for r in block),
                  block[-1][4],sum(r[5] for r in block),sum(r[6] for r in block),block[-1][10])


def sign(x):
    return int(x>0)-int(x<0)


def daily_state(raw):
    days=list(aggregate(raw,PER_DAY))
    out={}
    for d in range(60,len(days)+1):
        past=days[d-60:d]
        if None in past:
            continue
        close=[r.c for r in past]
        p=close[-1]
        fast=sum(close[-20:])/20
        slow=sum(close[-50:])/50
        slope=fast-sum(close[-25:-5])/20
        ma=sign(fast-slow) if (fast-slow)*slope>0 and (p-slow)*slope>0 else 0
        votes=[sign(p-close[-n-1]) for n in (7,21,49)]
        mom=sign(sum(votes)) if abs(sum(votes))==3 else 0
        hi=max(r.h for r in past[-30:])
        lo=min(r.l for r in past[-30:])
        channel=sign(p-(hi+lo)/2) if abs(p-(hi+lo)/2)>.25*(hi-lo) else 0
        common=sign(ma+mom+channel) if abs(ma+mom+channel)>=2 else 0
        out[d]=dict(ma=ma,momentum=mom,channel=channel,consensus=common,
                    hi=past[-1].h,lo=past[-1].l)
    return out


def event_flags(bars, i, day):
    b,prev,prior=bars[i],bars[i-1],bars[i-2]
    prev20=bars[i-20:i]
    if b is None or None in prev20 or b.h<=b.l:
        return {}
    hi=max(x.h for x in prev20)
    lo=min(x.l for x in prev20)
    vol=sum(x.v for x in prev20)/20
    span=sum(x.h-x.l for x in prev20)/20
    if not vol or not span or b.v<=0:
        return {}
    avg=sum(x.c*x.v for x in prev20)/(20*vol)
    position=(b.c-b.l)/(b.h-b.l)
    flow=b.buy/b.v-.5
    body=b.c-b.o
    recent_hi=max(x.h for x in prev20[-6:])
    recent_lo=min(x.l for x in prev20[-6:])
    side=sign(body)
    out={}
    if prev.c>max(x.h for x in prev20[:-1]) and b.l<=prev.c and b.c>prev.h:
        out["retest"]=1
    elif prev.c<min(x.l for x in prev20[:-1]) and b.h>=prev.c and b.c<prev.l:
        out["retest"]=-1
    if prev.v<vol*.8 and b.v>prev.v:
        if prev.c<prev.o and b.c>prev.h:
            out["pullback"]=1
        elif prev.c>prev.o and b.c<prev.l:
            out["pullback"]=-1
    if recent_hi-recent_lo<2*span and b.v>=vol:
        out["squeeze"]=int(b.c>recent_hi)-int(b.c<recent_lo)
    if b.l<lo and b.c>lo and position>.75:
        out["sweep"]=1
    elif b.h>hi and b.c<hi and position<.25:
        out["sweep"]=-1
    if abs(body)>1.5*span and b.v>2*vol and side*(position-.5)>.35:
        out["accel"]=side
    if prev.c<=avg<b.c and b.c>prev.h:
        out["reclaim"]=1
    elif prev.c>=avg>b.c and b.c<prev.l:
        out["reclaim"]=-1
    if prior.h>prev.h and prior.l<prev.l:
        out["inside"]=int(b.c>prior.h)-int(b.c<prior.l)
    if b.v>vol*1.4:
        out["absorb"]=int(flow<-.08 and position>.7)-int(flow>.08 and position<.3)
    if b.v>vol:
        out["level"]=int(prev.c<=day["hi"]<b.c)-int(prev.c>=day["lo"]>b.c)
    if b.h-b.l>2*span and abs(body)>span and flow*side>.05:
        out["burst"]=side
    return out


def detect(data, market):
    states={s:daily_state(raw) for s,(raw,_,_) in data.items()}
    result=defaultdict(list)
    for symbol,(raw,_,holes) in data.items():
        for size in (3,12):
            bars=list(aggregate(raw,size))
            previous={}
            for i in range(20,len(bars)):
                when=(i+1)*size
                if when>=len(raw) or when in holes:
                    continue
                d=when//PER_DAY
                day=states[symbol].get(d)
                if not day:
                    continue
                # Avoid using the last bar of a day to break its own range.
                ref=states[symbol].get(i*size//PER_DAY)
                if not ref:
                    continue
                flags=event_flags(bars,i,ref)
                if not flags:
                    continue
                market_direction=market.get(d,{}).get("consensus",0)
                for filt in FILTERS:
                    direction=day[filt] if filt!="market" else (
                        market_direction if market_direction==day["consensus"] else 0)
                    if not direction:
                        continue
                    for name,side in flags.items():
                        key=(filt,name,size)
                        if side==direction and when-previous.get(key,-1000)>=72:
                            result[key].append((when,symbol,direction))
                            previous[key]=when
    return {key:sorted(values) for key,values in result.items()}
