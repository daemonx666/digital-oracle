"""Deterministic indicators and isolated-margin simulation. All times are UTC ms."""
from __future__ import annotations

from math import isfinite
from statistics import pstdev

from .futures_market import PERIODS

START = 10_000.0
MAINTENANCE = 0.005
STRATEGIES = ("trend", "breakout", "revert")


def settings(data):
    config = {}
    for key, default, low, high in (
        ("margin", 100, 1, 2000), ("leverage", 2, 1, 20), ("fee", 5, 0, 100),
        ("slip", 2, 0, 100), ("stop", 1, 0.01, 50), ("take", 2, 0.01, 90),
        ("hold", 240, 1, 1440),
    ):
        val = data.get(key, default)
        if type(val) not in (int, float) or not isfinite(val) or not low <= val <= high:
            raise ValueError(f"{key} 范围为 {low} 至 {high}")
        if key in ("leverage", "hold") and int(val) != val:
            raise ValueError("杠杆和持仓分钟数必须为整数")
        config[key] = val
    return config


def indicators(bars):
    if not bars:
        return []
    fast = slow = bars[0]["c"]
    gain = loss = atr = dea = 0
    closes, result = [], []
    for i, b in enumerate(bars):
        c = b["c"]
        prev = closes[-1] if closes else c
        closes.append(c)
        fast += (c-fast)*2/13
        slow += (c-slow)*2/27
        diff = fast-slow
        dea += (diff-dea)*2/10
        n = min(i or 1, 14)
        gain += (max(0, c-prev)-gain)/n
        loss += (max(0, prev-c)-loss)/n
        atr += (max(b["h"], prev)-min(b["l"], prev)-atr)/min(i+1, 14)
        rsi = 100*gain/(gain+loss) if gain+loss else 50
        window = bars[max(0, i-19):i+1]
        mid = sum(closes[-20:])/len(window)
        width = 2*pstdev(closes[-20:])
        volume = sum(k["v"] for k in window)
        vwap = sum((k["h"]+k["l"]+k["c"])*k["v"]/3 for k in window)/volume if volume else None
        history = bars[max(0, i-20):i]
        signals = dict.fromkeys(STRATEGIES, 0)
        if i >= 39:
            if diff > 0 and result[-1]["macd"] <= 0:
                signals["trend"] = 1
            elif diff < 0 and result[-1]["macd"] >= 0:
                signals["trend"] = -1
            if c > max(k["h"] for k in history):
                signals["breakout"] = 1
            elif c < min(k["l"] for k in history):
                signals["breakout"] = -1
            if c < mid-width and rsi < 30:
                signals["revert"] = 1
            elif c > mid+width and rsi > 70:
                signals["revert"] = -1
        result.append(dict(ema12=fast, ema26=slow, macd=diff, signal=dea, hist=diff-dea, rsi=rsi,
                           atr=atr, mid=mid, upper=mid+width, lower=mid-width, vwap=vwap,
                           flow=2*b["buy"]-b["v"], signals=signals))
    return result


def open_position(symbol, side, price, stamp, config, source="manual"):
    if type(side) is not int or side not in (-1, 1):
        raise ValueError("方向错误")
    entry = price*(1 + side*config["slip"]/10000)
    size = config["margin"]*config["leverage"]
    return dict(symbol=symbol, side=side, entry=entry, qty=size/entry, opened=stamp, config=config,
                source=source, entry_fee=size*config["fee"]/10000, funding=0.0,
                stop=entry*(1-side*config["stop"]/100), take=entry*(1+side*config["take"]/100))


def liquidation(p):
    # Collateral plus signed funding and unrealized P&L equals maintenance.
    return max(0, (p["side"]*p["entry"]-(p["config"]["margin"]+p["funding"])/p["qty"])
               / (p["side"]-MAINTENANCE))


def pnl(p, price):
    return p["side"]*p["qty"]*(price-p["entry"])


def funding(p, rate, mark):
    p["funding"] -= p["side"]*p["qty"]*rate*mark


def close_position(p, price, stamp, reason):
    cfg = p["config"]
    fill = price*(1-p["side"]*cfg["slip"]/10000)
    fees = p["entry_fee"] + fill*p["qty"]*cfg["fee"]/10000
    net = pnl(p, fill) + p["funding"] - fees
    return {**p, "exit": fill, "closed": stamp, "reason": reason, "fees": fees,
            "net": max(-cfg["margin"]-p["entry_fee"], net)}


def trigger(p, low, high, mark_low, mark_high, timestamp):
    long = p["side"] == 1
    if (mark_low <= liquidation(p) if long else mark_high >= liquidation(p)):
        return "模拟强平"
    if (low <= p["stop"] if long else high >= p["stop"]):
        return "止损"
    if (high >= p["take"] if long else low <= p["take"]):
        return "止盈"
    if timestamp-p["opened"] >= p["config"]["hold"]*60_000:
        return "到期"
    return None


def stats(trades, equity):
    peak, dd = START, 0
    for value in equity:
        peak = max(peak, value)
        dd = max(dd, 1-value/peak)
    return dict(profit=sum(t["net"] for t in trades), count=len(trades), drawdown=dd*100,
                win=100*sum(t["net"] > 0 for t in trades)/len(trades) if trades else None,
                fees=sum(t["fees"] for t in trades), funding=sum(t["funding"] for t in trades))


def backtest(symbol, interval, strategy, config, bars, marks, rates):
    if strategy not in STRATEGIES:
        raise ValueError("未知策略")
    features = indicators(bars)
    start = len(bars)-len(marks)
    if start < 40 or not marks:
        raise ValueError("预热数据不足")
    cash, position, cursor, losses = START, None, 0, 0
    trades, curve = [], [cash]
    halted = False
    for i, mark in enumerate(marks, start):
        bar = bars[i]
        t = bar["t"]
        if mark["t"] != t:
            raise ValueError("标记价与成交价时间不匹配")
        end = t+PERIODS[interval]-1
        signal = features[i-1]["signals"][strategy]
        if not position and signal and not halted and config["margin"] <= cash*0.2:
            position = open_position(symbol, signal, bar["o"], t, config, strategy)
        p = position
        while cursor < len(rates) and rates[cursor][0] <= end:
            when, rate, price = rates[cursor]
            # Exchange timestamps can be a few ms after the hourly boundary.
            if p and p["opened"] < when//60_000*60_000:
                funding(p, rate, price)
            cursor += 1
        if p:
            reason = trigger(p, bar["l"], bar["h"], mark["l"], mark["h"], end+1)
            if reason or i == len(bars)-1:
                long = p["side"] == 1
                price = bar["c"]
                if reason == "模拟强平":
                    price = liquidation(p)
                elif reason == "止损":
                    price = (min if long else max)(p["stop"], bar["o"])
                elif reason == "止盈":
                    price = p["take"]
                trade = close_position(p, price, end, reason or "回测结束")
                trades.append(trade)
                cash += trade["net"]
                losses = losses + 1 if trade["net"] < 0 else 0
                halted = losses >= 3
                position = None
        floating = pnl(position, mark["c"])+position["funding"]-position["entry_fee"] if position else 0
        curve.append(cash+floating)
    return dict(stats=stats(trades, curve), trades=trades, curve=curve, halted=halted,
                start=marks[0]["t"], end=end, symbol=symbol, strategy=strategy, interval=interval, config=config)
