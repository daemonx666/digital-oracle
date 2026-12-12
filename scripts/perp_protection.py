"""Offline replay of small-wallet protection policies, no order endpoints."""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from math import floor

from scripts.perp_study import EXITS, STEP
from scripts.small_study import LIMITS, MMR

FEE = .0005
LEV = 20


@dataclass(frozen=True)
class Policy:
    reduce: bool = False
    lock: bool = False
    partial: bool = False
    cool: bool = False
    guard: bool = False


POLICIES = {
    "legacy": Policy(),
    "lock": Policy(lock=True),
    "partial": Policy(partial=True),
    "reduce": Policy(reduce=True),
    "cool": Policy(cool=True),
    "guard": Policy(guard=True),
    "defense": Policy(reduce=True, lock=True, guard=True, cool=True),
    "scaleout": Policy(reduce=True, lock=True, guard=True, cool=True, partial=True),
}


def order(cash, start, peak, losses, policy, stop, slip):
    """Bound exposure by both available margin and the remaining monthly loss budget."""
    notional = cash * 18
    if policy.reduce:
        notional *= .5 ** min(losses, 2)
    if policy.guard:
        # Dynamic floor on realized profits. Gaps, fees and liquidation can overshoot.
        reserve = max(.70 * start, start + .5 * (peak-start) if peak >= 1.3 * start else 0)
        risk = min(.12 * cash, max(0., cash-reserve))
        notional = min(notional, risk / (stop/100 + 2*(slip+FEE)))
    return notional


def fill(raw, rates, index, end, side, qty, symbol, profile, partial, slip, *, limits=LIMITS):
    """Exit once or in two pieces. Changes made at a close start on the next bar."""
    stop, take, hold = EXITS[profile]
    entry = raw[index][1] * (1+side*slip)
    amount = entry * qty
    fees = FEE * amount
    net = -fees
    carry = 0.
    funding = 0.
    loss = entry * (1-side*stop/100)
    target = entry * (1+side*take/100)
    midway = entry * (1+side*stop/100)
    step = limits[symbol][1]
    cut = floor(qty/step/2 + 1e-9)*step if partial else 0.
    scaled = False
    last = min(index+hold//5, end)-1
    # For max drawdown, retain the worst point before any close, and later
    # adverse points paired with the preceding marked peak.
    peak = low = 0.
    dips = []
    reason = None
    for j in range(index, last+1):
        t, o, h, l, c, _, _, mo, mh, ml, mc = raw[j]
        if j>index and t in rates:
            adjustment = -side*qty*mo*rates[t]
            carry += adjustment
            funding += adjustment
        adverse = ml if side==1 else mh
        margin = entry*qty/LEV
        value = carry + side*qty*(adverse-entry)
        liquidated = margin+value <= MMR*adverse*qty
        worst = net + (-margin if liquidated else value)
        low = min(low, worst)
        dips.append((peak, worst))
        if liquidated:
            net -= margin
            reason = "liquidation"
            break
        # Stop wins every ambiguous bar. Scale-out is never assumed ahead of a stop.
        if (l<=loss if side==1 else h>=loss):
            price = min(o,loss) if side==1 else max(o,loss)
            reason = "stop"
        else:
            if cut and not scaled and (h>=midway if side==1 else l<=midway):
                px = midway*(1-side*slip)
                commission = px*cut*FEE
                net += side*cut*(px-entry) + carry*cut/qty - commission
                carry *= (qty-cut)/qty
                qty -= cut
                fees += commission
                scaled = True
                loss = entry
            if (h>=target if side==1 else l<=target):
                price, reason = target, "take"
            elif j==last:
                price, reason = c, "time"
            else:
                peak = max(peak, net+side*qty*(mc-entry)+carry)
                continue
        px = price*(1-side*slip)
        commission = px*qty*FEE
        net += max(-margin, side*qty*(px-entry)+carry-commission)
        fees += commission
        break
    dips.append((peak,net))
    return dict(net=net, fees=fees, funding=funding, scaled=scaled, reason=reason,
                exit_index=j, low=min(low,net), peak=max(peak,net), dips=dips)


def month(data, events, begin, end, capital, profile, policy, slip=.0002, log=None, relaxed=False, cashout_at=None, *, limits=LIMITS):
    cash = high = peak = low = capital
    dd = fees = funding = 0.
    trades = skipped = liquidations = losses = scaled = 0
    min_value = 5 if relaxed else min(limits[s][0] for s in data)
    available = begin
    reason = "month_end"
    for pos in range(bisect_left(events, (begin,)), len(events)):
        i, sym, side = events[pos]
        if i>=end:
            break
        if i<available:
            continue
        raw, rates = data[sym]
        price = raw[i][1]*(1+side*slip)
        minimum, step = limits[sym]
        if relaxed:
            minimum = 5
        budget = order(cash, capital, high, losses, policy, EXITS[profile][0], slip)
        qty = floor(budget/(step*price))*step
        if qty<=0 or qty*min(price,raw[i][7])<minimum or price*qty*(1/LEV+FEE)>cash:
            skipped += 1
            continue
        trade = fill(raw, rates, i, end, side, qty, sym, profile, policy.partial, slip, limits=limits)
        for prior, worst in trade["dips"]:
            dd = max(dd, 1-(cash+worst)/max(peak, cash+prior))
        low = min(low, cash+trade["low"])
        peak = max(peak, cash+trade["peak"])
        before = cash
        cash += trade["net"]
        fees += trade["fees"]
        funding += trade["funding"]
        high = max(high, cash)
        trades += 1
        liquidations += trade["reason"]=="liquidation"
        scaled += trade["scaled"]
        losses = losses+1 if trade["net"]<0 else 0
        available = trade["exit_index"]+1
        if log is not None:
            log.append(dict(opened=raw[i][0], closed=raw[available-1][0]+STEP-1, symbol=sym,
                            side=side, qty=qty, before=before, after=cash, net=trade["net"],
                            fees=trade["fees"], funding=trade["funding"], reason=trade["reason"],
                            scaled=int(trade["scaled"])))
        if cashout_at is not None and cash>=cashout_at:
            reason="cashout"
            break
        if cash>=2*capital:
            reason="target"
            break
        if policy.lock and high>=1.5*capital and cash<=.8*high:
            reason="profit_lock"
            break
        if policy.guard and cash<=.70*capital:
            reason="budget"
            break
        if policy.cool and losses>=2:
            available += 24*12
        if cash*18 < min_value:
            reason="blocked"
            break
    return dict(start=capital, cash=cash, multiple=cash/capital, trades=trades, skipped=skipped,
                drawdown=dd*100, low=low, peak=peak, fees=fees, funding=funding, scaled=scaled,
                liquidations=liquidations, reason=reason, blocked=int(cash*18<min_value))
