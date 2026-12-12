"""Closed-bar intraday hypotheses. None of these place orders."""
from __future__ import annotations

from collections import namedtuple
from math import sqrt

Bar = namedtuple("Bar", "t o h l c v buy mark")
NAMES = {
    "ema": "EMA12/26 交叉", "break": "唐奇安20突破", "bands": "布林带与RSI反转",
    "macd": "MACD信号线交叉", "rsi": "RSI重返区间", "vwap": "VWAP顺势回踩",
    "squeeze": "窄幅盘整突破", "nr7": "七线最窄后突破", "wick": "扫前高低后回收",
    "climax": "放量长影反转", "absorb": "主动成交与收盘背离", "flow": "主动成交确认突破",
    "dry": "缩量回撤再启动", "failed": "破位次根失败", "opening": "UTC首小时区间突破",
    "yday": "前日高低突破", "weekend": "周末偏离回归", "premium": "合约偏离标记价回归",
    "impulse": "冲量后延续", "exhaust": "连续四根后衰竭", "pullback": "长趋势短周期超跌",
    "range": "低效率区间反转", "fund": "结算后拥挤反转", "shock": "大幅波动收复中点",
    "quiet": "低波动趋势释放", "channel": "48根新高低顺势",
}


def aggregate(raw, size):
    for i in range(0, len(raw), size):
        group = raw[i:i+size]
        if len(group) != size or group[0][0] % (size*300000):
            raise ValueError("incomplete or misaligned group")
        yield Bar(group[0][0], group[0][1], max(r[2] for r in group), min(r[3] for r in group),
                  group[-1][4], sum(r[5] for r in group), sum(r[6] for r in group), group[-1][10])


def edge(up, down):
    return int(bool(up))-int(bool(down))


def generate(raw, size, funding):
    """Return (next five-minute index, direction) by strategy. No look-ahead."""
    b = list(aggregate(raw, size))
    out = {name: [] for name in NAMES}
    fast = slow = long = b[0].c
    macd = hist = dea = gain = loss = atr = 0.0
    rsi = short_rsi = 50.0
    up2 = dn2 = 0.0
    widths, atrs, ranges, premiums = [], [], [], []
    yesterday = today = opening = day = None
    prev_break = 0
    for i, k in enumerate(b):
        prev = b[max(0, i-1)]
        c, delta = k.c, k.c-prev.c
        prev_slow, prev_hist, prev_macd, prev_rsi = slow, hist, macd, rsi
        fast += (c-fast)*2/13
        slow += (c-slow)*2/27
        long += (c-long)*2/101
        macd = fast-slow
        dea += (macd-dea)*.2
        hist = macd-dea
        gain += (max(delta, 0)-gain)/14
        loss += (max(-delta, 0)-loss)/14
        up2 = (up2+max(delta, 0))/2
        dn2 = (dn2+max(-delta, 0))/2
        rsi = 100*gain/(gain+loss) if gain+loss else 50
        short_rsi = 100*up2/(up2+dn2) if up2+dn2 else 50
        atr += (max(k.h, prev.c)-min(k.l, prev.c)-atr)/14
        atrs.append(atr/c)
        ranges.append(k.h-k.l)
        premiums.append(c/k.mark-1)
        if day != k.t//86400000:
            day, yesterday = k.t//86400000, today
            today = opening = (k.h, k.l)
        today = max(today[0], k.h), min(today[1], k.l)
        hour = k.t//3600000 % 24
        if hour == 0:
            opening = today
        if i < 20:
            continue
        window = b[i-19:i+1]
        mean = sum(x.c for x in window)/20
        sd = sqrt(sum((x.c-mean)**2 for x in window)/20)
        widths.append(sd/mean)
        if i < 100:
            continue
        prior = b[i-20:i]
        high, low = max(x.h for x in prior), min(x.l for x in prior)
        vol = sum(x.v for x in prior)
        vwap = sum(x.v*(x.c+x.h+x.l) for x in prior)/(3*vol) if vol else mean
        rv = 20*k.v/vol if vol else 0
        flow = k.buy/k.v if k.v else .5
        loc = (c-k.l)/(k.h-k.l) if k.h>k.l else .5
        z = (c-mean)/sd if sd else 0
        path = sum(abs(b[j].c-b[j-1].c) for j in range(i-19, i+1))
        eff = abs(c-b[i-20].c)/path if path else 0
        trend_up, trend_dn = c > long and fast > slow, c < long and fast < slow
        breakout = edge(c>high, c<low)
        fade = edge(z < -2 and rsi<30, z > 2 and rsi>70)
        squeeze = widths[-2] <= sorted(widths[-61:-1])[11]
        impulse = edge(c-k.o>1.5*atr and loc>.85, k.o-c>1.5*atr and loc<.15)
        premium = premiums[-1]-sum(premiums[-21:-1])/20
        rate = funding.get(k.t, 0)
        s = {
            "ema": edge(prev_macd<=0<macd, prev_macd>=0>macd),
            "break": breakout, "bands": fade,
            "macd": edge(prev_hist<=0<hist, prev_hist>=0>hist),
            "rsi": edge(prev_rsi<30<=rsi, prev_rsi>70>=rsi),
            "vwap": edge(trend_up and prev.c<=vwap<c, trend_dn and prev.c>=vwap>c),
            "squeeze": breakout if squeeze else 0,
            "nr7": edge(c>prev.h and trend_up,c<prev.l and trend_dn)
                   if ranges[-2]==min(ranges[-8:-1]) else 0,
            "wick": edge(k.l<low<c and loc>.7,k.h>high>c and loc<.3),
            "climax": edge(loc>.75 and k.l<low and c>k.o,loc<.25 and k.h>high and c<k.o)
                      if rv>2 else 0,
            "absorb": edge(flow<.40 and loc>.75 and k.l<low, flow>.60 and loc<.25 and k.h>high)
                      if rv>1.3 else 0,
            "flow": edge(breakout==1 and flow>.6,breakout==-1 and flow<.4) if rv>1.5 else 0,
            "dry": edge(trend_up and prev.l<prev_slow and c>prev.h,
                        trend_dn and prev.h>prev_slow and c<prev.l) if prev.v<vol/30 else 0,
            "failed": edge(prev_break==-1 and c>prev.h,prev_break==1 and c<prev.l),
            "opening": edge(prev.c<=opening[0]<c,prev.c>=opening[1]>c) if 1<=hour<6 else 0,
            "yday": edge(prev.c<=yesterday[0]<c,prev.c>=yesterday[1]>c) if yesterday else 0,
            "weekend": fade if (day+3)%7>=5 else 0,
            "premium": edge(premium<-.0008 and z<-1,premium>.0008 and z>1),
            "impulse": impulse if rv>2 else 0,
            "exhaust": edge(all(x.c<x.o for x in b[i-4:i]) and c>prev.h,
                            all(x.c>x.o for x in b[i-4:i]) and c<prev.l),
            "pullback": edge(c>long and short_rsi<8, c<long and short_rsi>92),
            "range": edge(z<-1.8,z>1.8) if eff<.15 else 0,
            "fund": edge(rate<-.0001 and c>k.o, rate>.0002 and c<k.o),
            "shock": edge(prev.o-prev.c>2*atr and c>(prev.o+prev.c)/2,
                          prev.c-prev.o>2*atr and c<(prev.o+prev.c)/2),
            "quiet": breakout if atrs[-2]<sum(atrs[-61:-1])/75 else 0,
            "channel": edge(trend_up and c>max(x.h for x in b[i-48:i]),
                            trend_dn and c<min(x.l for x in b[i-48:i])),
        }
        prev_break = breakout
        for name, direction in s.items():
            if direction:
                out[name].append(((i+1)*size, direction))
    return out


# Second research pass. These filters were motivated by the first two windows.
FILTERS = {
    "push": "放量延续·顺24小时方向", "fresh": "放量延续·逆转前24小时",
    "range12": "放量延续·12小时突破", "crowd": "放量延续·主动方向同向",
    "small": "放量延续·排除极端振幅", "large": "放量延续·实体至少1%",
    "weekday": "放量延续·只做工作日", "sync": "放量延续·至少两币共振",
    "solo": "放量延续·单币独立", "market": "放量延续·三币同向收线",
    "double": "放量延续·前一小时同向", "quiet_push": "放量延续·前四小时缩量",
}


def refine(history, base):
    """Masks on the same signal bar, with no future price or volume fields."""
    bars = {sym:list(aggregate(raw,12)) for sym,(raw,_) in history.items()}
    impulses = {sym:dict(rules["impulse"]) for sym,rules in base.items()}
    for sym, rules in base.items():
        rules.update({k:[] for k in FILTERS})
        series = bars[sym]
        for index, side in rules["impulse"]:
            i = index//12-1
            k = series[i]
            same = sum(s.get(index)==side for s in impulses.values())
            prior = series[i-12:i]
            tests = dict(
                push=side*(series[i-1].c-series[i-25].c)>0,
                fresh=side*(series[i-1].c-series[i-25].c)<=0,
                range12=k.c>max(x.h for x in prior) if side==1 else k.c<min(x.l for x in prior),
                crowd=side*(k.buy/k.v-.5)>.05,
                small=(k.h-k.l)/k.o<.025,
                large=abs(k.c/k.o-1)>=.01,
                weekday=(k.t//86400000+3)%7<5,
                sync=same>=2, solo=same==1,
                market=all(side*(other[i].c-other[i].o)>0 for other in bars.values()),
                double=side*(prior[-1].c-prior[-1].o)>0,
                quiet_push=sum(x.v for x in prior[-4:])*2<sum(x.v for x in prior[:-4]),
            )
            for name, valid in tests.items():
                if valid:
                    rules[name].append((index,side))
